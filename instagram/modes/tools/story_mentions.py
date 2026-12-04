import re
from collections import Counter
from contextlib import suppress
from datetime import datetime
from urllib.parse import urlsplit

from patchright.sync_api import Error, TimeoutError

from .chat_messages import MESSAGE_GROUPS, THREAD_PATH, THREAD_URL, chat_kind, thread_chat_mentions
from .mention import Mention, mention_time
from .history import load_more_rows, scroll_to_newest


STORY_MENTION = re.compile(r"\bmentioned you in (?:their|his|her|a) story\b", re.I)
CHAT_ROWS = 'a[href^="/direct/t/"], [role="button"]:has(abbr), button:has(abbr)'

# The accessible inbox row contains the sender, latest preview and a changing age.
CHAT_PREVIEW = """row => {
    const copy = row.cloneNode(true);
    const age = copy.querySelector('abbr,time');
    const date = age?.getAttribute('datetime') || age?.getAttribute('data-utime') || '';
    const recent = age?.innerText || age?.textContent || '';
    copy.querySelectorAll('abbr,time,button,[role="button"]').forEach(node => node.remove());
    return [row.getAttribute('href') || '', copy.textContent.trim(), date, recent, row.innerText];
}"""
MATCH_CHAT = f"""(listing, [preview, date]) => {{
    const read = {CHAT_PREVIEW};
    const matches = [...listing.querySelectorAll('{CHAT_ROWS}')].filter(row => {{
        const [href, currentPreview, currentDate] = read(row);
        return !href && row.checkVisibility() && currentPreview === preview && currentDate === date;
    }});
    return matches.length === 1 ? matches[0] : null;
}}"""


def thread_mentions(page):
    groups = page.get_by_role("main").locator(MESSAGE_GROUPS)
    composer = page.get_by_role("textbox").and_(page.locator('[contenteditable="true"]'))
    accept = page.get_by_role("button", name="Accept", exact=True)
    groups.or_(composer).or_(accept).first.wait_for(state="visible", timeout=6000)

    load_more_rows(groups, older_at_top=True)
    # Loading older history can remove the newest messages from the page. Bring them back before reading.
    scroll_to_newest(groups)

    thread = urlsplit(page.url).path.rstrip("/")
    occurrences = Counter()
    for message in groups.filter(has_text=STORY_MENTION).all():
        sender_link = message.get_by_role("link", name=re.compile(r"^Open the profile page of "))
        if not sender_link.count():
            continue
        sender = (sender_link.first.get_attribute("href") or "").strip("/")
        label = " ".join(message.inner_text().split())
        story = message.locator('a[href*="/stories/"]').first
        destination = story.get_attribute("href") if story.count() else ""
        key = (thread, sender, destination, label)
        occurrences[key] += 1
        date = message.locator("time, abbr").first
        timestamp, age = date.evaluate(
            "e => [e.getAttribute('datetime') || e.getAttribute('data-utime') || '', e.innerText]"
        ) if date.count() else ("", "")
        story_path = urlsplit(destination or "").path.rstrip("/")
        story_identity = re.fullmatch(rf"/stories/{re.escape(sender)}/[0-9]+", story_path, re.I)
        item = story_path if story_identity else ""
        yield Mention((*key, occurrences[key]), sender.lower(), label, mention_time(timestamp, age),
                      "story", thread + "/", item)


def scan_inbox_threads(page, path, checked, read_thread, *, story_previews=False):
    folder = page.url
    listing = page.get_by_role("navigation", name="Thread list")
    heading = listing.get_by_text(re.compile(r"^(?:Messages|Requests|Message requests|Hidden Requests)$", re.I))
    heading.first.wait_for(state="visible", timeout=6000)
    rows = listing.locator(CHAT_ROWS).filter(visible=True)
    try:
        rows.first.wait_for(state="visible", timeout=2000)
    except TimeoutError:
        return
    load_more_rows(rows)
    snapshots = rows.evaluate_all(f"rows => rows.map({CHAT_PREVIEW})")
    observed_at = datetime.now().astimezone()
    previous = checked.get(path, set())
    current = set()
    for index, (href, preview, date, age, display) in enumerate(snapshots):
        signature = (href, preview, date)
        fresh = re.fullmatch(r"(?:just now|now|\d+s|[01]m)", age.strip(), re.I)
        if signature in previous and not fresh:
            current.add(signature)
            continue
        if index >= rows.count():
            load_more_rows(rows)
        handle = None
        events = []
        try:
            if href:
                if not THREAD_PATH.fullmatch(href):
                    continue
                row = rows.and_(listing.locator(f'a[href="{href}"]'))
                if row.count() != 1:
                    continue
            else:
                handle = listing.evaluate_handle(MATCH_CHAT, [preview, date], timeout=2000)
                row = handle.as_element()
                if row is None:
                    continue
            row.click(timeout=4000)
            page.wait_for_url(THREAD_URL, timeout=4000)
            if href and urlsplit(page.url).path.rstrip("/") != href.rstrip("/"):
                continue
            events.extend(read_thread(date, age, display, observed_at))
            current.add(signature)
        except Error:
            if page.is_closed():
                return
            print("Babu could not verify one conversation. It will check again on a later scan.", flush=True)
        finally:
            if handle is not None:
                with suppress(Error):
                    handle.dispose()
            if not page.is_closed() and page.url != folder:
                page.goto(folder, wait_until="domcontentloaded", timeout=12000)
                heading.first.wait_for(state="visible", timeout=6000)
                try:
                    rows.first.wait_for(state="visible", timeout=2000)
                except TimeoutError:
                    pass

        if events:
            yield from events
        elif story_previews and STORY_MENTION.search(display) and not re.search(r"\bYou:", display, re.I):
            yield Mention(("story preview", *signature), None, display, mention_time(date, age))
    checked[path] = current


def read_story_mentions(page, path, checked, owner=None):
    def read_thread(date, age, display, observed_at):
        yield from thread_mentions(page)
        if owner and path == "direct/inbox":
            observations = checked.setdefault("chat_observations", {})
            groups = checked.setdefault("group_titles", {})
            yield from thread_chat_mentions(page, owner, date, age, observations, groups,
                                            observed_at=observed_at, preview_text=display)

    yield from scan_inbox_threads(page, path, checked, read_thread, story_previews=True)


def open_chat_list(page, path):
    response = page.goto(f"https://www.instagram.com/{path}/", wait_until="domcontentloaded", timeout=12000)
    if response and not response.ok:
        raise ValueError(f"Instagram returned HTTP {response.status}")
    location = urlsplit(page.url)
    if (location.scheme, location.netloc, location.path.rstrip("/")) != (
        "https", "www.instagram.com", f"/{path}"
    ):
        raise ValueError("Instagram redirected the chat list")


def accept_group_requests(page, verify_account):
    def accept_group(_date, _age, _display, _observed_at):
        scope = page.get_by_role("main")
        kind, title = chat_kind(scope, timeout=6000)
        target = urlsplit(page.url).path.rstrip("/") + "/"
        if kind != "group" or not title or not THREAD_PATH.fullmatch(target):
            return
        accept = scope.get_by_role("button", name="Accept", exact=True).filter(visible=True)
        accept.first.wait_for(state="visible", timeout=5000)
        if accept.count() != 1 or not verify_account():
            return
        accept.click(timeout=5000)
        composer = scope.get_by_role("textbox").and_(
            page.locator('[contenteditable="true"][aria-placeholder="Message..."]')
        ).filter(visible=True)
        composer.first.wait_for(state="visible", timeout=8000)
        accept.wait_for(state="hidden", timeout=4000)
        location = urlsplit(page.url)
        if (location.scheme, location.netloc, location.path.rstrip("/")) == (
            "https", "www.instagram.com", target.rstrip("/")
        ) and verify_account():
            yield target, title

    for path in ("direct/requests", "direct/requests/hidden"):
        if not verify_account():
            return
        try:
            open_chat_list(page, path)
            yield from scan_inbox_threads(page, path, {}, accept_group)
        except (Error, ValueError) as error:
            if page.is_closed():
                return
            print(f"The group request check was incomplete. {str(error).splitlines()[0]}", flush=True)


def read_inbox_groups(page):
    open_chat_list(page, "direct/inbox")

    def read_group(_date, _age, _display, _observed_at):
        kind, title = chat_kind(page.get_by_role("main"), timeout=6000)
        if kind == "group" and title:
            yield urlsplit(page.url).path.rstrip("/") + "/", title

    yield from scan_inbox_threads(page, "direct/inbox", {}, read_group)
