import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from ...profiles import INSTAGRAM_USERNAME
from .memory import event_id
from .mention import Mention


CHAT_LOG = '[data-pagelet="IGDMessagesList"]'
MESSAGE_GROUPS = '[role="group"]:has([aria-label="Message actions"])'
CHAT_KINDS = ("direct", "group")
THREAD_PATH = re.compile(r"/direct/t/[\w-]+/?")
THREAD_URL = re.compile(r"^https://www\.instagram\.com/direct/t/[^/?#]+/")
LOOKBACK = timedelta(minutes=15)
DAY = timedelta(hours=24)
DETAILS = re.compile(r"^(?:Open|Close) the details pane of the chat$")
TIMELINE_STAMP = re.compile(
    r"(?:(?:today|yesterday|mon|tue|wed|thu|fri|sat|sun|[a-z]{3} \d{1,2}(?:, \d{4})?)\s+)?"
    r"\d{1,2}:\d{2}(?:\s*[ap]m)?", re.I,
)

# Read the message body separately from its quoted reply, author, and action labels.
READ_MESSAGES = r"""(rows, owner) => {
    const log = rows[0]?.closest('[data-pagelet="IGDMessagesList"]');
    const marker = /^(?:(?:Today|Yesterday|Mon|Tue|Wed|Thu|Fri|Sat|Sun|[A-Za-z]{3} \d{1,2}(?:, \d{4})?)\s+)?\d{1,2}:\d{2}(?:\s*[AP]M)?$/i;
    const readTime = node => {
        if (!node || node.querySelector('[aria-roledescription="message"]')) return '';
        const time = node.matches('time[datetime]') ? node : node.querySelector('time[datetime]');
        const text = (node.innerText || '').trim().replace(/\s+/g, ' ');
        return time?.getAttribute('datetime') || (marker.test(text) ? text : '');
    };
    return rows.map(row => {
        const message = row.querySelector('[role="article"][aria-roledescription="message"]');
        const label = message?.getAttribute('aria-labelledby');
        const body = label ? document.getElementById(label) : message;
        const actions = row.querySelector('[aria-label="Message actions"]');
        const author = [...(actions?.querySelectorAll('[aria-label]') || [])]
            .map(node => node.getAttribute('aria-label'))
            .find(label => /^Reply to (?:message from |your message$)/i.test(label)) || '';
        const sender = /^Reply to your message$/i.test(author)
            ? owner : author.replace(/^Reply to message from /i, '').toLowerCase();
        const sentByOwner = sender === 'you' || sender === owner ||
            /^(?:You sent|Sent by you)\b/i.test(row.getAttribute('aria-label') || '');
        const text = (body?.innerText || '').trim();
        const links = [...(body?.querySelectorAll('a[href]') || [])];
        const mentions = links.some(link => {
            const url = new URL(link.href, location.origin);
            return /^(?:www\.)?instagram\.com$/i.test(url.hostname) &&
                url.pathname.replace(/\/$/, '').toLowerCase() === '/' + owner &&
                link.innerText.trim().toLowerCase() === '@' + owner;
        });
        const attachment = Boolean(body?.querySelector('img, video, audio, canvas')) ||
            links.some(link => /^\/(?:p|reel|stories)\//.test(new URL(link.href, location.origin).pathname));
        const directTime = row.querySelector('time[datetime]')?.getAttribute('datetime') ||
            row.getAttribute('data-timestamp') || message?.getAttribute('data-timestamp') || '';
        let divider = '';
        for (let node = row; node && node !== log && !divider; node = node.parentElement) {
            for (let sibling = node.previousElementSibling; sibling && !divider; sibling = sibling.previousElementSibling) {
                divider = readTime(sibling);
                if (sibling.querySelector('[aria-roledescription="message"]')) break;
            }
        }
        const quote = [...row.querySelectorAll('[aria-label]')].find(node =>
            !message?.contains(node) && /^Replied to\b/i.test(node.getAttribute('aria-label')));
        return {
            id: row.getAttribute('data-message-id') || message?.getAttribute('data-message-id') || '',
            sender: sentByOwner ? owner : sender, text, mentions, attachment,
            directTime, divider, quote: quote?.innerText?.trim() || '',
        };
    });
}"""


@dataclass(frozen=True)
class ChatMessage:
    item: str
    sender: str
    text: str
    tagged: bool
    attachment: bool
    earliest: datetime | None
    latest: datetime | None
    quote: str = ""


def chat_kind(scope, *, timeout=None):
    heading_selector = 'h2, [role="heading"][aria-level="2"]'
    group_header = scope.get_by_role("button", name=DETAILS).filter(
        has=scope.page.locator(heading_selector), visible=True
    )
    direct_header = scope.locator(
        'a[aria-label^="Open the profile page of "]:not(nav a, [role="navigation"] a, '
        f'{CHAT_LOG} a)'
    ).filter(visible=True)
    if timeout is not None:
        group_header.or_(direct_header).first.wait_for(state="visible", timeout=timeout)
    if group_header.count() == 1 and not direct_header.count():
        heading = group_header.locator(heading_selector)
        if heading.count() == 1:
            return "group", " ".join(heading.inner_text().split())
    if not group_header.count() and direct_header.count() == 1:
        path = urlsplit(direct_header.get_attribute("href") or "").path.strip("/")
        if INSTAGRAM_USERNAME.fullmatch(path):
            return "direct", path.lower()
    return "", ""


def parse_time(value, now):
    value = " ".join(value.split())
    if not value:
        return None
    try:
        if value.isascii() and value.isdigit():
            epoch = int(value)
            return datetime.fromtimestamp(epoch / 1000 if len(value) == 13 else epoch, now.tzinfo)
        if re.match(r"^\d{4}-\d\d-\d\d[T ]", value):
            moment = datetime.fromisoformat(value)
            return moment.astimezone(now.tzinfo)
    except (OSError, OverflowError, ValueError):
        return None
    if not TIMELINE_STAMP.fullmatch(value):
        return None
    date, clock = re.fullmatch(r"(.*?)(\d{1,2}:\d{2}(?:\s*[AP]M)?)", value, re.I).groups()
    try:
        clock = datetime.strptime(clock.upper().replace(" ", ""), "%I:%M%p" if clock[-1].isalpha() else "%H:%M")
        date = date.strip().lower()
        day = now.date()
        weekdays = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
        if date == "yesterday":
            day -= timedelta(days=1)
        elif date in weekdays:
            day -= timedelta(days=(day.weekday() - weekdays.index(date)) % 7)
        elif date not in ("", "today"):
            if "," in date:
                day = datetime.strptime(date, "%b %d, %Y").date()
            else:
                day = datetime.strptime(f"{date} {day.year}", "%b %d %Y").date()
                if day > now.date():
                    day = day.replace(year=day.year - 1)
        moment = datetime.combine(day, clock.time(), now.tzinfo)
        if not date and moment > now:
            moment -= timedelta(days=1)
        return moment if moment <= now else None
    except ValueError:
        return None


def inbox_time(date, age, now):
    exact = parse_time(date, now)
    if exact and exact <= now:
        return exact, exact
    age = age.strip().lower()
    if age in ("now", "just now"):
        return now - timedelta(minutes=1), now
    match = re.fullmatch(r"(\d+)\s*([smhdw])(?:\s+ago)?", age)
    if not match:
        return None, None
    interval = timedelta(seconds={"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[match[2]])
    latest = now - int(match[1]) * interval
    return latest - interval, latest


def message_rows(scope):
    return scope.locator(CHAT_LOG).locator(MESSAGE_GROUPS).filter(visible=True)


def read_messages(scope, owner, *, now=None, preview=None, preview_text="", previous=None):
    now = now or datetime.now().astimezone()
    rows = message_rows(scope)
    records = rows.evaluate_all(READ_MESSAGES, owner)
    occurrences = Counter()
    ids = []
    lower = []
    upper = []
    marker = None
    preview_start = preview_end = None
    if preview and records:
        tail = " ".join(records[-1]["text"].split())
        if not preview_text or (tail and tail in " ".join(preview_text.split())):
            preview_start, preview_end = inbox_time(*preview, now)
    observed_after = None
    previous_index = None
    for row in records:
        identity = (row["sender"], row["text"], row["attachment"])
        occurrences[identity] += 1
        item = row["id"] or event_id((*identity, occurrences[identity]))
        ids.append(item)
        marker = parse_time(row["divider"], now) or marker
        precise = parse_time(row["directTime"], now)
        earliest = precise or marker
        if not precise and observed_after and (not earliest or earliest < observed_after):
            earliest = observed_after
        if previous and item == previous[0]:
            observed_after = previous[1]
            previous_index = len(ids) - 1
        lower.append(earliest)
        upper.append(precise)

    # A divider bounds the start of a run. A later divider or the inbox age
    # bounds its end. Rows without a reliable lower bound stay undated.
    latest = preview_end
    for index in range(len(records) - 1, -1, -1):
        if index + 1 < len(records) and lower[index + 1] and lower[index + 1] != lower[index]:
            next_bound = lower[index + 1] + timedelta(minutes=1)
            latest = min(latest, next_bound) if latest else next_bound
        if upper[index]:
            latest = upper[index]
        upper[index] = latest
    if previous_index is not None:
        # Rows after the last observation arrived between then and now, even
        # when no divider or preview bound dates them (an unread group chat
        # previews as "N new messages", which carries no message text).
        for index in range(previous_index + 1, len(records)):
            upper[index] = upper[index] or now
    elif previous:
        # The observed message scrolled out of the loaded history; rows after
        # the owner's last reply are still newer than that observation.
        last_owner = max((index for index, row in enumerate(records) if row["sender"] == owner), default=-1)
        for index in range(last_owner + 1, len(records)):
            lower[index] = lower[index] or previous[1]
            upper[index] = upper[index] or now
    if records and preview_start and (not lower[-1] or preview_start > lower[-1]):
        lower[-1] = preview_start
    return [
        ChatMessage(item, row["sender"], row["text"], row["mentions"], row["attachment"],
                    start, end if not start or not end or start <= end else None, row["quote"])
        for item, row, start, end in zip(ids, records, lower, upper)
    ]


def preceding_context(messages, index, owner):
    trigger = messages[index]
    if not trigger.latest:
        return ()
    cutoff = trigger.latest - LOOKBACK
    eligible = [message for message in messages[:index]
                if message.earliest and message.latest and cutoff <= message.earliest <= trigger.latest
                and message.text and not message.attachment and INSTAGRAM_USERNAME.fullmatch(message.sender)]
    quote = " ".join(trigger.quote.split())
    matches = [message.item for message in eligible if quote and quote == " ".join(message.text.split())]
    quoted = matches[0] if len(matches) == 1 else None
    return tuple({"id": message.item, "sender": "Babu" if message.sender == owner else message.sender,
                  "text": message.text, "time": message.earliest.isoformat(), "quoted": message.item == quoted}
                 for message in eligible)


def thread_chat_mentions(page, owner, date, age, observations, group_titles, *, observed_at=None, preview_text=""):
    scope = page.get_by_role("main")
    kind, title = chat_kind(scope)
    target = urlsplit(page.url).path.rstrip("/") + "/"
    if not kind or not THREAD_PATH.fullmatch(target):
        return
    if kind == "group":
        group_titles[target] = title
    now = observed_at or datetime.now().astimezone()
    previous = observations.get(target)
    rows = read_messages(scope, owner, now=now, preview=(date, age), preview_text=preview_text, previous=previous)
    if not rows:
        return
    last = rows[-1]
    if last.earliest and last.latest:
        observations[target] = (last.item, last.earliest)
    previous_index = next((index for index, row in enumerate(rows) if previous and row.item == previous[0]), None)
    if previous_index is None:
        last_owner = max((index for index, row in enumerate(rows) if row.sender == owner), default=-1)
        start = max(last_owner + 1, len(rows) - 1) if kind == "direct" else last_owner + 1
    else:
        start = previous_index + 1
    for index in range(start, len(rows)):
        row = rows[index]
        if (row.sender == owner or not INSTAGRAM_USERNAME.fullmatch(row.sender)
                or not row.text or row.attachment or (kind == "group" and not row.tagged)
                or not row.latest or row.latest <= now - DAY):
            continue
        context = preceding_context(rows, index, owner)
        yield Mention((kind, target, row.item), row.sender, row.text, row.latest, kind, target, row.item,
                      chat_title=title, context=context)
