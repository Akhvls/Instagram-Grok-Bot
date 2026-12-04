import re
from collections import Counter
from urllib.parse import urlsplit

from .mention import Mention, mention_time, post_target, threaded_reply_target
from .history import load_more_rows
from .story_mentions import read_story_mentions


# These are the English labels Instagram uses on its web notification and chat lists.
ACTIVITY_MENTION = re.compile(r"^[\w.]+\s+(?:mentioned you|replied to your comment)\b", re.I)
ACTIVITY_REPLY = re.compile(r"^[\w.]+\s+replied to your comment\b", re.I)
ACTIVITY_ROWS = '[data-pressable-container="true"], [role="listitem"], li'

# Keep the event and its destination, excluding the changing age shown alongside it.
READ_ROWS = r"""rows => rows.filter(row => !rows.some(other => other !== row && row.contains(other))).map(row => {
    const copy = row.cloneNode(true);
    const date = copy.querySelector('time, abbr');
    const timestamp = date?.getAttribute('datetime') || date?.getAttribute('data-utime') || '';
    const age = date?.textContent || '';
    copy.querySelectorAll('time, abbr, [aria-hidden="true"]').forEach(node => node.remove());
    const links = [row, ...row.querySelectorAll('a[href]')].map(node => node.getAttribute('href') || '');
    const destination = links.find(href => /[?&]comment_id=|\/c\/\d+/.test(href)) ||
        links.find(href => /\/(?:p|reel|stories|direct\/t)\//.test(href)) || '';
    const text = (copy.textContent || '').trim();
    return {text, display: row.innerText, timestamp, destination, age, links};
})"""

RELATIVE_AGE = re.compile(
    r"(?:\s*[·•]\s*|\s+)(?:just now|\d+\s*(?:[smhdwy]|sec(?:ond)?s?|min(?:ute)?s?|hours?|days?|weeks?)(?: ago)?)$",
    re.I,
)


def read_mentions(page, path, checked_chats, owner=None):
    response = page.goto(f"https://www.instagram.com/{path}/", wait_until="domcontentloaded", timeout=12000)
    if response and not response.ok:
        raise ValueError(f"Instagram returned HTTP {response.status}")
    location = urlsplit(page.url)
    if location.hostname != "www.instagram.com" or location.path.strip("/") != path:
        raise ValueError("Instagram redirected the tab; check sign-in or account prompts")

    if path != "notifications":
        yield from read_story_mentions(page, path, checked_chats, owner)
        return

    scope = page.get_by_role("main")
    rows = scope.locator(ACTIVITY_ROWS).filter(visible=True)
    empty_or_loaded = scope.get_by_text(re.compile(
        r"^(?:This (?:week|month)|Today|Yesterday|Earlier|Suggested for you|No notifications yet)$", re.I
    ))
    rows.or_(empty_or_loaded).filter(visible=True).first.wait_for(state="visible", timeout=6000)
    load_more_rows(rows)

    records = rows.filter(has_text=ACTIVITY_MENTION).evaluate_all(READ_ROWS)
    occurrences = Counter()
    for row in records:
        display = " ".join(row["display"].split())
        if not ACTIVITY_MENTION.search(display):
            continue
        label = RELATIVE_AGE.sub("", display)
        key = (path, row["destination"], row["timestamp"], RELATIVE_AGE.sub("", row["text"]))
        occurrences[key] += 1
        actor = display.split()[0].lower()
        verified = any(urlsplit(link).path == f"/{actor}/" for link in row["links"] if link.startswith("/"))
        text = row["text"] or label
        is_reply = bool(ACTIVITY_REPLY.match(label))
        destination, comment = post_target(row["destination"])
        nested_post, parent, child = threaded_reply_target(row["destination"])
        if nested_post:
            destination, comment = nested_post, child
        kind = ""
        item = ""
        if is_reply or comment or re.search(r"\bmentioned you in (?:a|their|his|her) comment\b", label, re.I):
            kind, item = "comment", comment
        elif re.search(r"\bmentioned you in (?:a|their|his|her) (?:caption|post|reel)\b", label, re.I):
            kind, item = "caption", destination
        yield Mention((*key, occurrences[key]), actor if verified else None, text,
                      mention_time(row["timestamp"], row["age"]), kind, destination, item, parent, is_reply)
