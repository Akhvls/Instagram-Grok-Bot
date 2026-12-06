import json
import re
from dataclasses import dataclass, replace
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from patchright.sync_api import TimeoutError

from .mention import post_target, threaded_reply_target
from .chat_messages import CHAT_KINDS, MESSAGE_GROUPS, THREAD_PATH, chat_kind, message_rows, read_messages
from .story_mentions import STORY_MENTION
from .history import load_more_rows, scroll_to_newest


COMMENT_LINK = 'a[href*="/c/"]:has(time), a[href*="comment_id="]:has(time)'
REPLY_BUTTON = "*[self::button or @role='button'][normalize-space()='Reply']"
MORE_REPLIES = re.compile(r"^View (?:all )?(?:\d+ )?(?:more )?repl", re.I)
COMMENT_MUTATIONS = {
    "usePolarisCommentCreateMutation": "replied_to_comment_fbid",
    "PolarisPostCommentInputRevampedMutation": "replied_to_comment_id",
}


class ReplyBlocked(ValueError):
    pass


class RequestPending(ReplyBlocked):
    pass


def unique(locator, message):
    locator = locator.filter(visible=True)
    locator.first.wait_for(state="visible", timeout=4000)
    if locator.count() != 1:
        raise ReplyBlocked(message)
    return locator


def profile_link(scope, user):
    return scope.locator(f'a[href="/{user}/" i]').filter(visible=True)


def tag(user, *other_users):
    names = "|".join(re.escape(name) for name in (user, *other_users))
    return re.compile(rf"(?<![\w.])@(?:{names})(?!\w|\.[\w.])", re.I)


def comment_rows(scope):
    return scope.locator('li, [data-comment-id]').filter(visible=True)


def has_exact_text(scope, text):
    return scope.get_by_text(text, exact=True).filter(visible=True).count() > 0


def post_scope(page):
    articles = page.get_by_role("article").filter(visible=True)
    if articles.count() == 1:
        return articles
    scope = unique(page.get_by_role("main"), "The original Instagram post is ambiguous")
    scope.locator('textarea[aria-label^="Add a comment"]').wait_for(state="visible", timeout=6000)
    return scope


def comment_row(link, author):
    author_link = f"a[@href='/{author}/'][normalize-space() and not(starts-with(normalize-space(), '@'))]"
    return link.locator(f"xpath=ancestor::*[.//{REPLY_BUTTON} and .//{author_link}][1]")


def visible_comment_text(row, sender):
    return row.evaluate("""(row, sender) => {
        const body = row.cloneNode(true);
        body.querySelectorAll('time, button, [role=button], [aria-hidden=true], [data-comment-id]').forEach(node => node.remove());
        const author = [...body.querySelectorAll('a')].find(link =>
            link.getAttribute('href')?.toLowerCase() === `/${sender}/` && !link.textContent.trim().startsWith('@'));
        if (!author) return '';
        author.remove();
        return body.textContent.replace(/\\s+/g, ' ').trim();
    }""", sender)


def open_post(page, mention):
    destination, _ = post_target(mention.target)
    if not destination or destination != mention.target:
        raise ReplyBlocked("The original Instagram post is missing")
    if mention.kind == "comment" and mention.root_comment:
        if not re.fullmatch(r"[0-9]+", mention.root_comment):
            raise ReplyBlocked("The parent comment has no reliable ID")
        destination += f"c/{mention.root_comment}/"
    navigate(page, destination)
    return post_scope(page)


def resolve_comment(page, mention, owner, former_usernames=()):
    expected = " ".join(mention.text.partition(":")[2].split())
    if not tag(owner, *former_usernames).search(expected) or expected.endswith(("…", "...")):
        return mention
    scope = open_post(page, mention)
    matches = set()
    for link in scope.locator(COMMENT_LINK).filter(visible=True).all():
        destination, item = post_target(link.get_attribute("href") or "")
        if destination != mention.target or not item:
            continue
        row = comment_row(link, mention.sender)
        if row.count() == 1 and visible_comment_text(row, mention.sender) == expected:
            matches.add(item)
    if len(matches) == 1:
        return replace(mention, item=matches.pop())
    return mention


def root_comment_link(scope, post, root):
    link = unique(scope.locator(COMMENT_LINK).and_(scope.locator(
        f'a[href$="/c/{root}/"], a[href*="/c/{root}/?"], a[href$="/c/{root}"], '
        f'a[href$="comment_id={root}"], a[href*="comment_id={root}&"]'
    )), "The parent comment permalink is ambiguous")
    if post_target(link.get_attribute("href") or "") != (post, root):
        raise ReplyBlocked("The comment link did not identify the original comment")
    return link


def resolve_reply_parent(page, mention, owner, watched):
    if mention.parent or not mention.item:
        return mention
    for root in sorted(watched - {mention.item}):
        candidate = replace(mention, parent=root)
        try:
            open_reply_target(page, candidate, owner)
        except (ReplyBlocked, TimeoutError):
            continue
        return candidate
    return mention


def comment_request_matches(request, parent, draft, *, root=None):
    location = urlsplit(request.url)
    if (request.method != "POST" or location.scheme != "https" or location.hostname != "www.instagram.com"
            or location.path.rstrip("/") != "/api/graphql"):
        return None
    fields = parse_qs(request.post_data or "")
    parent_field = COMMENT_MUTATIONS.get(fields.get("fb_api_req_friendly_name", [""])[0])
    if parent_field is None:
        return None
    try:
        data = json.loads(fields["variables"][0])["data"]
        return str(data[parent_field]) in (parent, root) and " ".join(data["comment_text"].split()) == draft
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def post_threaded_reply(page, post, parent, draft, *, root=None):
    allowed = False
    rejected = False

    def guard(route):
        nonlocal allowed, rejected
        request = route.request
        if request.method in ("GET", "HEAD", "OPTIONS"):
            route.fallback()
            return
        matches = comment_request_matches(request, parent, draft, root=root)
        if matches and not allowed and not rejected:
            allowed = True
            route.fallback()
        else:
            rejected = rejected or matches is False
            route.abort()

    page.route("**/*", guard)
    try:
        post.click(timeout=4000)
        deadline = monotonic() + 3
        while not allowed and not rejected and monotonic() < deadline:
            page.wait_for_timeout(100)
    finally:
        try:
            if not allowed and not page.is_closed():
                # Discard any queued browser submission before removing the guard.
                page.goto("about:blank", wait_until="commit", timeout=4000)
        finally:
            if not page.is_closed():
                page.unroute("**/*", guard)
    if not allowed:
        detail = "Instagram sent a different reply target" if rejected else "Instagram did not expose a verified reply target"
        raise ReplyBlocked(f"{detail}. Babu blocked the post.")


def read_caption(scope, sender, mention_tag):
    header = scope.locator("header")
    heading = scope.get_by_role("heading", level=1).filter(has_text=mention_tag, visible=True)
    if heading.count() == 1 and profile_link(header, sender).count():
        return heading, heading.inner_text(timeout=3000)

    # On standalone posts Instagram can render the caption without a heading.
    # Its author and text appear above the first comment permalink.
    candidates = scope.locator('span[dir="auto"], h1').filter(has_text=mention_tag, visible=True)
    found = []
    for candidate in candidates.all():
        text = candidate.evaluate("""(caption, sender) => {
            const main = caption.closest('main, [role=main]');
            if (!main) return '';
            const boundary = main.querySelector('a[href*="/c/"]:has(time), a[href*="comment_id="]:has(time), textarea');
            if (!boundary || !(caption.compareDocumentPosition(boundary) & Node.DOCUMENT_POSITION_FOLLOWING)) return '';
            const author = [...main.querySelectorAll('a[href]')].find(a => /^\\/[A-Za-z0-9._]+\\/$/.test(a.getAttribute('href')));
            if (author?.getAttribute('href').toLowerCase() !== `/${sender}/`) return '';
            if (!(author.compareDocumentPosition(caption) & Node.DOCUMENT_POSITION_FOLLOWING)) return '';
            return caption.innerText.trim();
        }""", sender)
        if text:
            found.append((candidate, text))
    texts = {text for _, text in found}
    if len(texts) == 1:
        return found[0]

    # A people-tag mention puts no @tag in the caption text. The notification
    # already established the mention; verify the post by its author and its
    # one caption instead of demanding the tag inside the caption.
    candidates = scope.locator('span[dir="auto"], h1').filter(visible=True)
    found = []
    for candidate in candidates.all():
        text = candidate.evaluate("""(caption) => {
            const main = caption.closest('main, [role=main]');
            if (!main) return '';
            const boundary = main.querySelector('a[href*="/c/"]:has(time), a[href*="comment_id="]:has(time), textarea');
            if (!boundary || !(caption.compareDocumentPosition(boundary) & Node.DOCUMENT_POSITION_FOLLOWING)) return '';
            const author = [...main.querySelectorAll('a[href]')].find(a => /^\\/[A-Za-z0-9._]+\\/$/.test(a.getAttribute('href')));
            if (!author || !(author.compareDocumentPosition(caption) & Node.DOCUMENT_POSITION_FOLLOWING)) return '';
            return caption.innerText.trim();
        }""")
        # The caption block carries the author, age, and caption together;
        # header and comment author labels are single short lines.
        if text and "\n" in text and len(text) >= 20:
            found.append((candidate, text))
    texts = {text for _, text in found}
    if len(texts) == 1:
        return found[0]
    raise ReplyBlocked("The original caption or its author could not be verified")


@dataclass
class ReplyTarget:
    page: object
    mention: object
    owner: str
    scope: object
    item: object
    text: str
    comment_link: object = None
    reply_permalink: str = ""
    fallback: bool = False

    def outgoing(self):
        if self.mention.kind == "story":
            groups = self.scope.locator(MESSAGE_GROUPS).filter(visible=True).all()
            for group in groups:
                if group.and_(self.item).count():
                    break
            else:
                raise ReplyBlocked("The original Story message is missing")

            for group in groups[groups.index(group) + 1:]:
                sent = group.and_(self.scope.locator('[aria-label^="You sent" i]'))
                if profile_link(group, self.owner).count() or sent.count():
                    yield group
                elif not group.get_by_role("link", name=re.compile(r"^Open the profile page of ")).count():
                    raise ReplyBlocked("A later message could not be attributed")
            return

        if self.mention.kind == "comment":
            if self.comment_link is not None:
                yield from self.live_comment_replies()
                return
            more = self.item.get_by_role("button", name=MORE_REPLIES)
            for _ in range(3):
                if not more.first.is_visible():
                    break
                more.first.click(timeout=4000)
            if more.first.is_visible():
                raise ReplyBlocked("Some existing comment replies are hidden")
            rows = comment_rows(self.item)
            for row in rows.all():
                if profile_link(row, self.owner).count() and not comment_rows(row).count():
                    yield row
        else:
            yield from self.tagged_post_replies()

    def tagged_post_replies(self):
        recipient = tag(self.mention.sender)
        for link in self.scope.locator(COMMENT_LINK).filter(visible=True).all():
            row = comment_row(link, self.owner)
            if row.count() == 1 and recipient.search(visible_comment_text(row, self.owner)):
                yield row
        for row in comment_rows(self.scope).all():
            if (profile_link(row, self.owner).count() and not comment_rows(row).count()
                    and recipient.search(row.inner_text())):
                yield row

    def live_comment_replies(self):
        self.expand_thread_replies()
        for link in self.threaded_links(self.scope).all():
            if not self.exact_reply_permalink(link):
                continue
            row = comment_row(link, self.owner)
            if (row.count() == 1 and row.locator(COMMENT_LINK).filter(visible=True).count() == 1
                    and visible_comment_text(row, self.owner)):
                yield row

    def expand_thread_replies(self):
        # The timestamp permalink is inside the parent comment. Its outer group
        # contains just that comment until Instagram expands it with a reply control.
        count = self.comment_link.evaluate("""(link, children) => {
            const pattern = /^(?:View (?:all )?(?:\\d+ )?(?:more )?|Hide )repl/i;
            let depth = 0;
            for (let node = link.parentElement; node && !node.matches('main,[role=main]'); node = node.parentElement) {
                depth++;
                const links = [...node.querySelectorAll('a:has(time)')].filter(a =>
                    /\\/c\\/|[?&]comment_id=/.test(a.href));
                if (links[0] !== link || links.some(a => a !== link && !a.pathname.startsWith(children))) return 0;
                const toggles = [...node.querySelectorAll('button,[role=button]')].filter(b => pattern.test(b.innerText.trim()));
                if (toggles.length === 1) return depth;
            }
            return 0;
        }""", f"{self.mention.target}c/{self.mention.root_comment}/r/")
        if count:
            thread = self.comment_link.locator(f"xpath=ancestor::*[{count}]")
            more = thread.get_by_role("button", name=MORE_REPLIES)
            for _ in range(3):
                if not more.first.is_visible():
                    break
                label = more.first.inner_text().strip()
                before = self.threaded_links(self.scope).count()
                more.first.click(timeout=4000)
                deadline = monotonic() + 4
                while more.first.is_visible() and more.first.inner_text().strip() == label:
                    if self.threaded_links(self.scope).count() > before:
                        break
                    if monotonic() >= deadline:
                        raise ReplyBlocked("Instagram did not load the existing comment replies")
                    self.page.wait_for_timeout(150)
            if more.first.is_visible():
                raise ReplyBlocked("Some existing comment replies are hidden")

    def threaded_links(self, scope):
        return scope.locator(f'a[href*="/c/{self.mention.root_comment}/r/"]:has(time)').filter(visible=True)

    def exact_reply_permalink(self, link):
        post, parent, reply = threaded_reply_target(link.get_attribute("href") or "")
        if (post, parent) == (self.mention.target, self.mention.root_comment) and reply:
            return f"https://www.instagram.com{post}c/{parent}/r/{reply}/"
        return ""

    def threaded_reply_links(self):
        return {link for item in self.threaded_links(self.scope).all() if (link := self.exact_reply_permalink(item))}

    def post_level_matches(self, draft):
        if self.mention.kind in CHAT_KINDS:
            messages = read_messages(self.scope, self.owner)
            for index, message in enumerate(messages):
                if message.item == self.mention.item:
                    return {row.item for row in messages[index + 1:]
                            if row.sender == self.owner and row.text == draft and not row.attachment}
            # The original scrolled out of the loaded history (it can also
            # vanish mid-send in a busy chat); any new outgoing copy of the
            # draft still confirms the send.
            return {row.item for row in messages
                    if row.sender == self.owner and row.text == draft and not row.attachment}
        if self.mention.kind != "comment":
            return set()
        if self.comment_link is None:
            rows = self.scope.locator('[data-comment-id]:not([data-comment-id] [data-comment-id])').filter(visible=True)
            return {item for row in rows.all() if (item := row.get_attribute("data-comment-id"))
                    and visible_comment_text(row, self.owner) == draft}

        matches = set()
        for link in self.scope.locator(COMMENT_LINK).filter(visible=True).all():
            href = link.get_attribute("href") or ""
            post, item = post_target(href)
            if (post != self.mention.target or not item or item == self.mention.root_comment
                    or urlsplit(href).path.rstrip("/") != f"{post}c/{item}"):
                continue
            row = comment_row(link, self.owner)
            if row.count() == 1 and visible_comment_text(row, self.owner) == draft:
                matches.add(item)
        return matches

    def existing_reply(self, draft=None, top_level_before=None, threaded_before=()):
        self.reply_permalink = ""
        if self.mention.kind in CHAT_KINDS:
            if draft and top_level_before is not None:
                matches = self.post_level_matches(draft).difference(top_level_before)
                if len(matches) == 1:
                    return "confirmed"
                if len(matches) > 1:
                    return "ambiguous"
            return None
        any_outgoing = False
        for row in self.outgoing():
            permalink = ""
            if self.mention.kind == "comment":
                links = self.threaded_links(row)
                if links.count() != 1:
                    continue
                permalink = self.exact_reply_permalink(links)
                if not permalink or permalink in threaded_before:
                    continue
            if draft and (has_exact_text(row, draft) or
                          (self.comment_link is not None and visible_comment_text(row, self.owner) == draft)):
                self.reply_permalink = permalink
                return "confirmed"
            any_outgoing = True
            self.reply_permalink = permalink
        if draft and top_level_before is not None:
            new_comments = self.post_level_matches(draft).difference(top_level_before)
            if len(new_comments) == 1:
                return "separate"
        if any_outgoing and not self.mention.parent:
            return "answered" if self.mention.kind == "comment" else "ambiguous"
        return None

    def prepare(self, text):
        if self.mention.kind == "story" or self.mention.kind in CHAT_KINDS:
            composer = unique(self.scope.get_by_role("textbox").and_(self.scope.locator(
                '[contenteditable="true"][aria-placeholder="Message..."]'
            )), "The DM composer is ambiguous")
            if composer.inner_text(timeout=3000).strip():
                raise ReplyBlocked("The conversation already has a draft")
            composer.fill(text, timeout=4000)
            if self.mention.kind == "story":
                return lambda: composer.press("Enter", timeout=4000)

            def send_message():
                location = urlsplit(self.page.url)
                if ((location.scheme, location.netloc) != ("https", "www.instagram.com")
                        or location.path.rstrip("/") != self.mention.target.rstrip("/")):
                    raise ReplyBlocked("Instagram switched to a different conversation")
                if composer.inner_text(timeout=3000).strip() != text:
                    raise ReplyBlocked("The Instagram draft changed before sending")
                composer.press("Enter", timeout=4000)

            return send_message

        composer = unique(self.scope.get_by_role("textbox").and_(self.scope.locator(
            'textarea[placeholder="Add a comment…"], textarea[aria-label="Add a comment…"], '
            'textarea[placeholder="Add a comment..."], textarea[aria-label="Add a comment..."]'
        )), "The post composer is ambiguous")
        if composer.input_value(timeout=3000).strip():
            raise ReplyBlocked("The post already has a comment draft")

        form = composer.locator("xpath=ancestor::form[1]")
        if self.mention.kind == "comment":
            control = self.item.get_by_role("button", name="Reply", exact=True).filter(visible=True)
            if control.count() != 1:
                raise ReplyBlocked("The comment Reply control is ambiguous")
            control.click(timeout=4000)
            element = composer.element_handle(timeout=3000)
            prefix = composer.input_value(timeout=3000)
            recipient = prefix.strip()
            replying = form.locator("xpath=..").get_by_text(
                re.compile(rf"^Replying to\s+@?{re.escape(self.mention.sender)}$", re.I)
            ).filter(visible=True)
            has_indicator = replying.count() == 1
            if recipient and recipient.lower() != f"@{self.mention.sender}":
                raise ReplyBlocked("The Reply control selected another author")
            if not element.evaluate("field => document.activeElement === field") or (not recipient and not has_indicator):
                raise ReplyBlocked("Instagram did not confirm the comment reply target")
            if recipient and not text.lower().startswith(recipient.lower() + " "):
                raise ReplyBlocked("The draft does not match the selected reply target")

            # Keep Instagram's prefilled recipient and type only the rest of the reply.
            suffix = text[len(recipient):].lstrip()
            if recipient and not prefix[-1].isspace():
                suffix = " " + suffix
            composer.press("End", timeout=4000)
            self.page.keyboard.insert_text(suffix)

            def post_reply():
                same_composer = element.evaluate(
                    "(field, text) => field.isConnected && document.activeElement === field && field.value === text",
                    prefix + suffix,
                )
                if not same_composer or control.count() != 1 or (has_indicator and replying.count() != 1):
                    raise ReplyBlocked("Instagram left reply mode before posting. The draft needs review.")
                post_threaded_reply(self.page, post, self.mention.item, text, root=self.mention.parent or None)
        else:
            composer.fill(text, timeout=4000)

        post = unique(form.get_by_role("button", name="Post", exact=True), "The Post button is ambiguous")
        if not post.is_enabled(timeout=3000):
            raise ReplyBlocked("Instagram did not enable the Post button")
        if self.mention.kind == "comment":
            return post_reply
        return lambda: post.click(timeout=4000)


def navigate(page, path):
    response = page.goto(f"https://www.instagram.com{path}", wait_until="domcontentloaded", timeout=12000)
    if response and not response.ok:
        raise ReplyBlocked(f"Instagram returned HTTP {response.status} for the reply target")
    location = urlsplit(page.url)
    if location.hostname != "www.instagram.com" or location.path.rstrip("/") != path.rstrip("/"):
        raise ReplyBlocked("Instagram did not open the original reply target")


def open_reply_target(page, mention, owner, former_usernames=(), fallback_text=""):
    if mention.kind in CHAT_KINDS:
        if not THREAD_PATH.fullmatch(mention.target):
            raise ReplyBlocked("The original Instagram conversation is missing")
        navigate(page, mention.target)
        scope = unique(page.get_by_role("main"), "The Instagram conversation is ambiguous")
        accept = scope.get_by_role("button", name="Accept", exact=True).filter(visible=True)
        rows = message_rows(scope)
        rows.or_(accept).first.wait_for(state="visible", timeout=7000)
        if accept.count():
            raise RequestPending("Accept this message request in Instagram first")
        kind, title = chat_kind(scope)
        if kind != mention.kind or (kind == "direct" and title != mention.sender):
            raise ReplyBlocked("The Instagram conversation type or participant changed")
        load_more_rows(rows, older_at_top=True)
        # Loading older history can remove the newest messages from the page. Bring them back before reading.
        scroll_to_newest(rows)
        matches = [row for row in read_messages(scope, owner) if row.item == mention.item]
        if not matches and fallback_text:
            # Busy chats scroll the original out of the loaded history. The
            # thread itself verified above, and the mention text was captured
            # when queued, so answer in the same chat instead of parking it.
            return ReplyTarget(page, mention, owner, scope, None, fallback_text, fallback=True)
        if len(matches) != 1 or matches[0].sender != mention.sender:
            raise ReplyBlocked("The original Instagram chat message could not be verified")
        message = matches[0]
        if message.attachment or not message.text or (kind == "group" and not message.tagged):
            raise ReplyBlocked("The original Instagram chat message is no longer eligible")
        return ReplyTarget(page, mention, owner, scope, None, message.text)

    if mention.kind == "story":
        if not re.fullmatch(r"/direct/t/[\w-]+/", mention.target):
            raise ReplyBlocked("The original Story conversation is missing")
        navigate(page, mention.target)
        scope = unique(page.get_by_role("main"), "The Instagram conversation is ambiguous")
        if scope.get_by_role("button", name="Accept", exact=True).filter(visible=True).count():
            raise RequestPending("Accept this message request in Instagram first")
        groups = scope.locator(MESSAGE_GROUPS).filter(has_text=STORY_MENTION)
        if re.fullmatch(rf"/stories/{re.escape(mention.sender)}/[0-9]+", mention.item, re.I):
            groups = groups.filter(has=page.locator(f'a[href*="{mention.item}/"], a[href$="{mention.item}"]'))
        elif re.fullmatch(r"[\w:-]+", mention.item):
            groups = groups.and_(scope.locator(f'[data-message-id="{mention.item}"]'))
        else:
            raise ReplyBlocked("The Story message has no reliable ID")
        item = unique(groups.filter(has=profile_link(page, mention.sender)).filter(
            has=page.locator(f'a[href*="/stories/{mention.sender}/"]')
        ), "The original Story message is ambiguous")
        return ReplyTarget(page, mention, owner, scope, item, "")

    scope = open_post(page, mention)
    mention_tag = tag(owner, *former_usernames)
    if mention.kind == "caption":
        caption, text = read_caption(scope, mention.sender, mention_tag)
        return ReplyTarget(page, mention, owner, scope, caption, text)

    if not mention.item.isascii() or not mention.item.isdigit():
        raise ReplyBlocked("The parent comment has no reliable ID")
    if mention.parent:
        root = root_comment_link(scope, mention.target, mention.parent)
        target = ReplyTarget(page, mention, owner, scope, None, "", root)
        target.expand_thread_replies()
        links = target.threaded_links(scope).and_(scope.locator(
            f'a[href$="/r/{mention.item}/"], a[href$="/r/{mention.item}"], a[href*="/r/{mention.item}/?"]'
        ))
        if links.count() != 1 or threaded_reply_target(links.get_attribute("href") or "") != (
            mention.target, mention.parent, mention.item
        ):
            raise ReplyBlocked("The original Instagram reply could not be verified")
        item = comment_row(links, mention.sender)
        if item.count() != 1 or item.locator(COMMENT_LINK).filter(visible=True).count() != 1:
            raise ReplyBlocked("The original Instagram reply author could not be verified")
        text = visible_comment_text(item, mention.sender)
        if not text or (not mention.is_reply and not mention_tag.search(text)):
            raise ReplyBlocked("The original Instagram reply text could not be verified")
        target.item, target.text = item, text
        return target

    item = scope.locator(f'[data-comment-id="{mention.item}"]').filter(has=profile_link(page, mention.sender))
    if item.count() == 1:
        body = unique(item.get_by_text(mention_tag), "The original mention text is ambiguous")
        return ReplyTarget(page, mention, owner, scope, item, body.inner_text(timeout=3000))

    link = root_comment_link(scope, mention.target, mention.item)
    item = comment_row(link, mention.sender)
    if item.count() != 1:
        raise ReplyBlocked("The original Instagram comment author could not be verified")
    text = visible_comment_text(item, mention.sender)
    if not mention_tag.search(text):
        raise ReplyBlocked("The original Instagram mention could not be verified")
    return ReplyTarget(page, mention, owner, scope, item, text, link)
