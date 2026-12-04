import re
from datetime import datetime

from ...profiles import INSTAGRAM_USERNAME, choose_option
from .chat_messages import DAY, THREAD_PATH
from .memory import event_id, read_json, write_json
from .providers import SENSITIVE


TURN_LIMIT = 8
TEMPORARY_FILE = "temporary.json"


def new_period(cutoff=""):
    return {"cutoff": cutoff, "expires_at": "", "messages": {}, "turns": {},
            "session": "", "answered": 0, "summary": "", "sent_context": []}


def read_period(path, now):
    data = read_json(path, None)
    if data is None:
        return new_period()
    expires = data["expires_at"]
    if expires and datetime.fromisoformat(expires) <= now:
        data = new_period(expires)
        write_json(path, data)
    return data


def prune_chat_memory(profiles_dir, now):
    for profile in profiles_dir.iterdir():
        if not profile.is_dir() or profile.is_symlink() or (profile / "SingletonLock").is_symlink():
            continue
        for path in (profile / "memory" / "account-ids").glob(f"*/chats/*/{TEMPORARY_FILE}"):
            read_period(path, now)


def prune_account_chats(root, now):
    for path in (root / "chats").glob(f"*/{TEMPORARY_FILE}"):
        read_period(path, now)


def chat_folder(root, target):
    if not THREAD_PATH.fullmatch(target):
        raise ValueError("Missing a verified Instagram conversation")
    return root / "chats" / target.rstrip("/").rsplit("/", 1)[-1]


def remember_group(root, target, title):
    path = chat_folder(root, target) / "chat.json"
    current = read_json(path, None)
    if current != {"kind": "group", "title": title}:
        write_json(path, {"kind": "group", "title": title})
        return current is None
    return False


def edit_group_memory(root):
    groups = [path for path in sorted((root / "chats").glob("*/chat.json"))
              if read_json(path, {}).get("kind") == "group"]
    if not groups:
        print("Babu hasn't found a group chat on this account yet.")
        return
    options = [(f"{read_json(path, {})['title']} ({path.parent.name})", None) for path in groups]
    selected = choose_option(options + [("Back", None)], title="Choose a group chat")
    if selected is None or selected == len(groups):
        return
    path = groups[selected].with_name("core.json")
    members = read_json(path, {})
    for username, description in sorted(members.items()):
        print(f"@{username} — {description}")
    username = input("Member username (Enter to go back): ").strip().lower().removeprefix("@")
    if not username:
        return
    if not INSTAGRAM_USERNAME.fullmatch(username) or username in (".", ".."):
        print("Enter an Instagram username, such as @alex.")
        return
    description = input("Description (Enter to go back, or /remove to remove this member): ").strip()
    if description == "/remove":
        members.pop(username, None)
    elif description and len(description) <= 240 and not SENSITIVE.search(description):
        members[username] = description
    elif description:
        print("Enter a short description without private contact or account details.")
        return
    else:
        return
    write_json(path, members)


def shareable_text(text, limit=1600):
    return bool(text and len(text) <= limit and not SENSITIVE.search(text))


class ChatMemory:
    def __init__(self, root, mention, *, now=None):
        self.folder = chat_folder(root, mention.target)
        self.path = self.folder / TEMPORARY_FILE
        self.now = now or datetime.now().astimezone()
        self.data = read_period(self.path, self.now)
        self.mention = mention
        self.receipt = event_id(mention.identity)

    @property
    def chat(self):
        return self.data["session"]

    def remember_chat(self, url):
        if self.chat != url:
            self.data["session"] = url
            if not url:
                self.data["sent_context"] = []
                self.data["answered"] = 0
                self.data["summary"] = self.recent_exchange()
            self.save()

    def save(self):
        write_json(self.path, self.data)

    def capture(self):
        cutoff = self.data["cutoff"]
        if self.mention.time <= self.now - DAY or (cutoff and self.mention.time < datetime.fromisoformat(cutoff)):
            return False
        if not self.data["expires_at"]:
            self.data["expires_at"] = (self.now + DAY).isoformat()
        turns = self.data["turns"]
        if self.receipt in turns:
            return True
        entry = {"id": self.receipt, "context": [], "quoted": ""}
        messages = self.data["messages"]
        for message in self.mention.context:
            if cutoff and datetime.fromisoformat(message["time"]) < datetime.fromisoformat(cutoff):
                continue
            if shareable_text(message["text"]):
                item = message["id"]
                messages.setdefault(item, {field: message[field] for field in ("sender", "text", "time")})
                entry["context"].append(item)
                if message["quoted"]:
                    entry["quoted"] = item
        if shareable_text(self.mention.text):
            messages.setdefault(self.mention.item, {"sender": self.mention.sender, "text": self.mention.text,
                                                   "time": self.mention.time.isoformat()})
        turns[self.receipt] = entry
        # Bound retained text even when a group is unusually busy.
        self.data["messages"] = dict(sorted(messages.items(), key=lambda pair: pair[1]["time"])[-350:])
        self.save()
        return True

    def mark_result(self, turn, stage, result):
        turn[stage] = result
        self.save()

    @property
    def turn(self):
        return self.data["turns"].get(self.receipt)

    def posted(self, reply, *, used_provider=True):
        turn = self.turn
        if turn is None or "posted" in turn:
            return
        turn["posted"] = reply
        turn.pop("draft", None)
        turn.pop("result", None)
        if used_provider:
            self.data["answered"] += 1
        self.save()

    def recent_exchange(self, limit=12):
        messages = [message for message in self.data["messages"].values()
                    if datetime.fromisoformat(message["time"]) < self.mention.time][-limit:]
        replies = [turn["posted"] for receipt, turn in self.data["turns"].items()
                   if receipt != self.receipt and "posted" in turn][-4:]
        return {"messages": messages, "recent_babu_replies": replies}

    def payload(self, turn):
        messages = self.data["messages"]
        sent = set(self.data["sent_context"])
        quoted = turn["quoted"]
        # The quote gets first priority. Fill the remaining prompt budget with recent unseen messages.
        available = [item for item in turn["context"] if item in messages and item != quoted and item not in sent]
        recent = []
        total = len(messages.get(quoted, {}).get("text", ""))
        for item in reversed(available[-32:]):
            length = len(messages[item]["text"])
            if total + length > 6000:
                break
            recent.append(item)
            total += length
        recent.reverse()
        payload = {"recent_messages": [messages[item] for item in recent]}
        if quoted in messages:
            payload["message_replied_to"] = messages[quoted]
            recent.append(quoted)
        if not self.chat:
            members = read_json(self.folder / "core.json", {})
            payload["members"] = {name: about for name, about in members.items() if shareable_text(about, 240)}
            if self.data["summary"]:
                payload["earlier_discussion"] = self.data["summary"]
        return payload, recent

    def context_sent(self, items):
        self.data["sent_context"] = list(dict.fromkeys(self.data["sent_context"] + items))[-350:]
        self.save()

    def rotate(self, summary):
        self.data.update(session="", summary=summary, answered=0, sent_context=[])
        self.save()


def validate_summary(result):
    if set(result) != {"summary"} or not isinstance(result["summary"], str):
        raise ValueError("The provider returned an invalid conversation summary")
    if not shareable_text(result["summary"], 1800) or re.search(r"[\x00-\x08]", result["summary"]):
        raise ValueError("The provider's conversation summary could not be used")
