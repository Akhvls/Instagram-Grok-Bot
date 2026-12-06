from datetime import datetime
import re
from time import monotonic, time

from patchright.sync_api import Error

from ..profiles import INSTAGRAM_USERNAME, instagram_account_id
from .tools.chat_memory import ChatMemory, prune_account_chats, remember_group
from .tools.chat_messages import CHAT_KINDS
from .tools.commands import CommandConfigError, command_reply
from .tools.conversations import Conversation
from .tools.perplexity import Perplexity
from .tools.memory import ProfileMemory, event_id, read_json, write_json
from .tools.mentions import read_mentions
from .tools.providers import PrivateQuestion, ProviderUnavailable
from .tools.replies import ReplyBlocked, RequestPending, open_reply_target, resolve_comment, resolve_reply_parent
from .tools.reply_queue import ReplyQueue


SOURCES = (("Notifications", "notifications"), ("Inbox", "direct/inbox"), ("Requests", "direct/requests"))
REPLY_LOCATION = {
    "comment": "under the original comment",
    "caption": "on the original post",
    "story": "in the Story conversation",
    "direct": "in the direct conversation",
    "group": "in the group conversation",
}
CHAT_POSITIONS = "chat_positions.json"


class Persistance:
    name = "Persistance"
    interval_seconds = 25

    def __init__(self):
        self.source_failures = {}
        self.source_retry_at = {}

    def run(self, page, profile_dir, *, username=None, account_id=None, previous_username=None, chromium=None):
        if not username or username in (".", ".."):
            print("Persistance needs to verify the signed-in Instagram username before replying.", flush=True)
            return
        username = username.lower()
        if not account_id or instagram_account_id(page) != account_id:
            print("Persistance could not confirm the signed-in Instagram session.", flush=True)
            return
        verify_account = lambda: instagram_account_id(page) == account_id
        memory = ProfileMemory(profile_dir, account_id, username, previous_username)
        queue = ReplyQueue(memory)
        provider = Perplexity(chromium)
        positions = read_json(memory.root / "state" / CHAT_POSITIONS, {})
        checked_chats = {"chat_observations": {
            target: (item, datetime.fromisoformat(earliest)) for target, (item, earliest) in positions.items()
        }}
        unidentified = set()
        print("Persistance is catching up on older mentions before starting regular checks.", flush=True)
        try:
            if self.check(page, username, queue, provider, checked_chats, unidentified, verify_account) is False:
                return
            if not page.is_closed():
                print("Startup check complete. Persistance will check about every 25 seconds.", flush=True)
            delay = self.interval_seconds
            while not page.is_closed():
                page.wait_for_timeout(delay * 1000)
                if page.is_closed():
                    break
                started = monotonic()
                if self.check(page, username, queue, provider, checked_chats, unidentified, verify_account) is False:
                    return
                delay = max(0, self.interval_seconds - (monotonic() - started))
        except Error:
            if not page.is_closed():
                raise
        finally:
            provider.close()

    def check(self, page, owner, queue, provider, checked_chats, unidentified, verify_account=None):
        if not self.still_signed_in(verify_account):
            return False
        now = datetime.now().astimezone()
        queue.memory.prune(now)
        prune_account_chats(queue.memory.root, now)
        queue.recover_memory()
        watched = queue.watched_comments()
        last_positions = checked_chats.get("chat_observations", {}).copy()
        for source, path in SOURCES:
            if page.is_closed():
                return
            # A rate-limited source (Instagram answers 429) stays skipped
            # until its backoff expires; the other sources keep checking.
            if monotonic() < self.source_retry_at.get(source, 0):
                continue
            missing_ids = []
            try:
                for mention in read_mentions(page, path, checked_chats, owner):
                    if not self.still_signed_in(verify_account):
                        return False
                    if queue.memory.before_start(mention):
                        continue
                    if mention.is_reply:
                        roots = watched.get(mention.target, set())
                        if not roots or not mention.identity or queue.has_seen(mention) or mention.sender == owner:
                            continue
                        if not INSTAGRAM_USERNAME.fullmatch(mention.sender) or mention.sender in (".", ".."):
                            continue
                        try:
                            mention = resolve_reply_parent(page, mention, owner, roots)
                        except (Error, ReplyBlocked):
                            if page.is_closed():
                                return
                            continue
                        if mention.parent in roots:
                            self.record(mention, owner, source, queue, unidentified)
                    elif (mention.kind == "comment" and mention.target and not mention.item
                            and mention.sender and INSTAGRAM_USERNAME.fullmatch(mention.sender)):
                        if not queue.has_seen(mention) and event_id(mention.key) not in unidentified:
                            missing_ids.append(mention)
                    else:
                        self.record(mention, owner, source, queue, unidentified)
                self.source_failures[source] = 0
                self.source_retry_at[source] = 0
            except (Error, ValueError) as error:
                if page.is_closed():
                    return
                failures = self.source_failures.get(source, 0) + 1
                self.source_failures[source] = failures
                backoff = min(120 * 2 ** (failures - 1), 900)
                self.source_retry_at[source] = monotonic() + backoff
                print(f"{source} check incomplete. {str(error).splitlines()[0]} Retrying in {backoff}s.", flush=True)
                # A failed navigation can leave the tab on an error page and
                # interrupt the next source's navigation; settle it first.
                try:
                    page.goto("about:blank", timeout=5000)
                except Error:
                    pass
            for mention in missing_ids:
                try:
                    mention = resolve_comment(page, mention, owner, queue.memory.former_usernames_for(mention))
                except (Error, ReplyBlocked):
                    if page.is_closed():
                        return
                if not self.still_signed_in(verify_account):
                    return False
                self.record(mention, owner, source, queue, unidentified)
            if path == "direct/inbox":
                for target, title in checked_chats.pop("group_titles", {}).items():
                    if remember_group(queue.memory.root, target, title):
                        print(f"Found group chat {title!r}. Edit members in Group chat memory at startup.", flush=True)
                positions = checked_chats.get("chat_observations", {})
                if positions != last_positions:
                    write_json(queue.memory.root / "state" / CHAT_POSITIONS,
                               {target: (item, earliest.isoformat()) for target, (item, earliest) in positions.items()})

        for mention in queue.supersede_older_chat_jobs():
            print(f"@{mention.sender}: Superseded by a newer mention in the same chat.", flush=True)
        deferred_chats = set()
        for _, job, mention in queue.pending():
            if page.is_closed():
                return
            chat_message = mention.kind in CHAT_KINDS
            if chat_message and mention.target in deferred_chats:
                continue
            if job.get("retry_at", 0) > time():
                if chat_message:
                    deferred_chats.add(mention.target)
                continue
            try:
                if not self.still_signed_in(verify_account):
                    return False
                self.reply(page, owner, queue, provider, job, mention, verify_account)
            except RequestPending as error:
                self.retry(queue, job, mention, str(error))
            except (PrivateQuestion, ReplyBlocked) as error:
                queue.status(job, "review", reason=str(error))
                print(f"@{mention.sender}: {error}", flush=True)
            except ProviderUnavailable as error:
                self.retry(queue, job, mention, str(error))
            except (Error, ValueError) as error:
                if page.is_closed():
                    return
                reason = str(error).splitlines()[0]
                if job["status"] == "sending":
                    reason = f"Couldn't confirm the reply {REPLY_LOCATION[mention.kind]}"
                if job.get("attempts", 0) >= 4:
                    queue.status(job, "review", reason=reason)
                    print(f"@{mention.sender}: {reason}. Review the original thread in Instagram.", flush=True)
                else:
                    self.retry(queue, job, mention, reason)
            if chat_message and job["status"] in ("pending", "drafted", "sending"):
                deferred_chats.add(mention.target)
        return True

    @staticmethod
    def still_signed_in(verify_account):
        if verify_account is None or verify_account():
            return True
        print("Instagram's signed-in account changed. Persistance is stopping.", flush=True)
        return False

    @staticmethod
    def record(mention, owner, source, queue, unidentified):
        sender = mention.sender
        if sender == owner:
            return
        if not mention.identity or not INSTAGRAM_USERNAME.fullmatch(sender) or sender in (".", ".."):
            receipt = event_id(mention.key)
            if receipt not in unidentified:
                print(f"[{source}] A mention has no verified sender or reply target. Review it in Instagram.", flush=True)
                unidentified.add(receipt)
            return
        if mention.kind in CHAT_KINDS:
            if queue.has_seen(mention) or not ChatMemory(queue.memory.root, mention).capture():
                return
        if queue.discover(mention):
            activity = {"direct": "direct message", "group": "group mention"}.get(
                mention.kind, "comment follow-up" if mention.is_reply else f"{mention.kind} mention"
            )
            print(f"[{source}] Queued a {activity} from @{sender}.", flush=True)

    @staticmethod
    def retry(queue, job, mention, reason):
        delay = queue.retry(job, reason)
        print(f"@{mention.sender} ({mention.kind} {mention.item}): {reason}. Checking again in {delay}s.", flush=True)

    def reply(self, page, owner, queue, provider, job, mention, verify_account=None):
        chat = ChatMemory(queue.memory.root, mention) if mention.kind in CHAT_KINDS else None
        former_usernames = queue.memory.former_usernames_for(mention)
        checking_send = job["status"] == "sending"
        if chat is not None and not checking_send and chat.turn is None:
            raise ReplyBlocked("The queued chat message's temporary context expired")
        fallback_text = ""
        if chat is not None:
            fallback_text = chat.data["messages"].get(mention.item, {}).get("text", "")
        target = open_reply_target(page, mention, owner, former_usernames, fallback_text=fallback_text)
        if chat is not None and job["status"] == "drafted" and job.get("source") != event_id(target.text):
            raise ReplyBlocked("The original chat message changed before the draft could be sent")
        top_level_before = job.get("top_level_before", []) if checking_send else None
        threaded_before = job.get("threaded_before", [])
        compare_draft = checking_send or (chat is None and not mention.parent)
        existing = target.existing_reply(job.get("draft") if compare_draft else None, top_level_before, threaded_before)
        if existing == "confirmed":
            self.sent(queue, job, mention, target.reply_permalink)
            return
        if existing == "separate":
            raise ReplyBlocked("Posted as a separate comment. Needs review.")
        if existing == "answered":
            queue.status(job, "answered", reply_permalink=target.reply_permalink)
            print(f"@{mention.sender}: Found an existing reply in the comment thread.", flush=True)
            return
        if checking_send:
            raise ReplyBlocked(f"Couldn't find the reply {REPLY_LOCATION[mention.kind]}. Needs review.")
        if existing == "ambiguous":
            raise ReplyBlocked("An earlier reply may already exist. Review the original thread in Instagram.")

        if job["status"] == "pending":
            original_text = target.text
            try:
                local_reply = command_reply(original_text, owner, *former_usernames)
            except CommandConfigError as error:
                raise ReplyBlocked(str(error)) from error
            if local_reply is not None:
                result = {"reply": local_reply, "memory_changes": []}
            elif chat is not None:
                result = provider.generate_chat(original_text, mention, owner, chat)
            elif mention.kind == "story":
                result = {"reply": "Thanks for the Story mention!", "memory_changes": []}
            else:
                context = queue.memory.load(mention.sender)
                result = provider.generate(original_text, mention, context, Conversation(queue.memory, mention))
            text = " ".join(result["reply"].split())
            if not text or len(text) > 800 or re.search(r"(?<![\w@])@[\w.]+", text):
                raise ReplyBlocked("The draft needs review before sending in Instagram")
            if mention.kind in ("comment", "caption"):
                text = f"@{mention.sender} {text}"
            details = {"source": event_id(original_text)} if chat is not None else {}
            if local_reply is not None:
                details["local_command"] = True
            queue.status(job, "drafted", draft=text, result=result, retry_at=0, attempts=0, **details)
            # The sender may have received a reply while the draft was being prepared.
            target = open_reply_target(page, mention, owner, former_usernames, fallback_text=original_text)
            if chat is not None and target.text != original_text:
                raise ReplyBlocked("The chat message changed while the draft was being made")
            if target.existing_reply():
                raise ReplyBlocked("An earlier reply appeared while the draft was being made")

        if verify_account and not verify_account():
            return
        top_level_before = sorted(target.post_level_matches(job["draft"]))
        if mention.parent:
            threaded_before = sorted(target.threaded_reply_links())
        send = target.prepare(job["draft"])
        if verify_account and not verify_account():
            return
        queue.status(job, "sending", retry_at=0, attempts=0, top_level_before=top_level_before,
                     threaded_before=threaded_before)
        send()
        deadline = monotonic() + 6
        while monotonic() < deadline:
            placement = target.existing_reply(job["draft"], top_level_before, threaded_before)
            if placement == "confirmed":
                self.sent(queue, job, mention, target.reply_permalink)
                return
            if placement == "separate":
                raise ReplyBlocked("Posted as a separate comment. Needs review.")
            if chat is not None and placement == "ambiguous":
                raise ReplyBlocked("Multiple outgoing chat messages matched the draft")
            page.wait_for_timeout(350)
        raise ValueError("Instagram did not confirm the outgoing reply")

    @staticmethod
    def sent(queue, job, mention, permalink):
        queue.status(job, "sent", reply_permalink=permalink)
        queue.recover_memory()
        print(f"@{mention.sender}: Instagram showed the sent {mention.kind} reply.", flush=True)
