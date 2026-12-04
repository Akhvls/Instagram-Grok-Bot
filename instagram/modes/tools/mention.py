import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit


@dataclass(frozen=True)
class Mention:
    key: tuple
    sender: str | None
    text: str
    time: datetime
    kind: str = ""
    target: str = ""
    item: str = ""
    parent: str = ""
    is_reply: bool = False
    chat_title: str = ""
    context: tuple = ()

    @property
    def root_comment(self):
        return self.parent or self.item

    @property
    def identity(self):
        if self.sender and self.kind and self.target and self.item:
            return self.kind, self.target, self.item
        return None


def post_target(href):
    location = urlsplit(href)
    if location.scheme not in ("", "https") or location.netloc not in ("", "www.instagram.com", "instagram.com"):
        return "", ""
    match = re.fullmatch(r"(/(?:p|reel)/[A-Za-z0-9_-]+/)(?:c/([0-9]+)/?)?", location.path)
    if not match:
        return "", ""
    post, comment = match.groups()
    comment = comment or parse_qs(location.query).get("comment_id", [""])[0]
    return post, comment if comment.isascii() and comment.isdigit() else ""


def threaded_reply_target(href):
    location = urlsplit(href)
    if location.scheme not in ("", "https") or location.netloc not in ("", "www.instagram.com", "instagram.com"):
        return "", "", ""
    match = re.fullmatch(r"(/(?:p|reel)/[A-Za-z0-9_-]+/)c/([0-9]+)/r/([0-9]+)/?", location.path)
    return match.groups() if match else ("", "", "")


def mention_time(timestamp="", age=""):
    now = datetime.now().astimezone()
    try:
        if timestamp.isdigit():
            return datetime.fromtimestamp(int(timestamp), now.tzinfo)
        if timestamp:
            return datetime.fromisoformat(timestamp).astimezone()
    except (ValueError, OverflowError, OSError):
        pass
    short = re.fullmatch(
        r"(\d+)\s*(s|m|h|d|w|mo|y|seconds?|minutes?|hours?|days?|weeks?|months?|years?)(?:\s+ago)?",
        age.strip(), re.I,
    )
    if short:
        units = dict(s=1, m=60, h=3600, d=86400, w=604800, mo=2592000, y=31536000)
        unit = short[2].lower()
        return now - timedelta(seconds=int(short[1]) * units["mo" if unit.startswith("mo") else unit[0]])
    for fmt in ("%b %d, %Y", "%b %d"):
        try:
            date = datetime.strptime(age.strip(), fmt)
        except ValueError:
            continue
        if fmt == "%b %d":
            date = date.replace(year=now.year)
            if date.date() > now.date():
                date = date.replace(year=now.year - 1)
        return date.astimezone()
    return now  # Some Story messages expose no timestamp. Use first observation.
