import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from ...profiles import INSTAGRAM_USERNAME


REPLY_QUEUE_FILE = "mention_replies.json"
REPLY_STATUS_ORDER = ("pending", "drafted", "sending", "review", "answered", "sent")


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def event_id(key):
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()


def validate(result):
    if not isinstance(result, dict) or set(result) != {"reply", "memory_changes"}:
        raise ValueError("Unexpected reply fields")
    if not isinstance(result["reply"], str) or not result["reply"].strip():
        raise ValueError("The provider returned an empty reply")
    changes = result["memory_changes"]
    if not isinstance(changes, list):
        raise ValueError("Expected a list of memory changes")
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError("Invalid memory change")
        op = change.get("op")
        fields = {"op", "scope", "key"}
        if op == "set":
            fields.add("value")
            if not isinstance(change.get("value"), str) or not change["value"].strip():
                raise ValueError("Missing memory value")
        if (op not in ("set", "delete") or set(change) != fields
                or change["scope"] not in ("core", "general")
                or not isinstance(change["key"], str)
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", change["key"])):
            raise ValueError("Invalid memory operation, scope or key")


def legacy_sources(memory, usernames, previous_username):
    archived = memory / "account-ids"
    claimed = {name for path in archived.glob("*/account.json")
               for name in read_json(path, {})["legacy_usernames"]}
    original_owner = read_json(memory / "account.json", previous_username)
    sources = {}
    for username in usernames:
        root = memory if username == original_owner else memory / "accounts" / username
        if username not in claimed and ((root / "state").is_dir() or (root / "users").is_dir()):
            sources[username] = root
    return sources


def import_legacy(sources, destination):
    jobs = {}
    processed = set()
    users = {}
    for source in sources:
        state = source / "state"
        files = {path.relative_to(source): read_json(path, {})
                 for path in (source / "users").glob("*/*.json") if path.name in ("core.json", "general.json")}
        processed.update(read_json(state / "processed_mentions.json", []))
        pending = read_json(state / "pending.json", None)
        if pending:
            sender = pending["sender"]
            if not INSTAGRAM_USERNAME.fullmatch(sender) or sender in (".", ".."):
                raise ValueError("Missing a verified Instagram username")
            for scope, contents in pending["files"].items():
                if scope not in ("core", "general"):
                    raise ValueError("Invalid pending memory file")
                files[Path("users") / sender.lower() / f"{scope}.json"] = contents
            processed.add(pending["id"])
        for path, contents in files.items():
            users.setdefault(path, {}).update(contents)
        for receipt, job in read_json(state / REPLY_QUEUE_FILE, {}).items():
            existing = jobs.get(receipt)
            if existing is None or REPLY_STATUS_ORDER.index(job["status"]) >= REPLY_STATUS_ORDER.index(existing["status"]):
                jobs[receipt] = job

    for path, contents in users.items():
        write_json(destination / path, contents)
    if jobs:
        write_json(destination / "state" / REPLY_QUEUE_FILE, jobs)
    if processed:
        write_json(destination / "state" / "processed_mentions.json", sorted(processed))


class ProfileMemory:
    def __init__(self, profile_dir, account_id, username, previous_username=None, *, former_username=None):
        if not account_id or not re.fullmatch(r"[0-9]+", account_id):
            raise ValueError("Missing a verified Instagram account ID")
        memory = Path(profile_dir) / "memory"
        self.root = memory / "account-ids" / account_id
        owner_file = self.root / "account.json"
        now = datetime.now().astimezone().isoformat()
        username = username.lower()
        previous_username = previous_username.lower() if previous_username else None
        owner = read_json(owner_file, None)
        if owner is None:
            names = (username,) if username == previous_username else ()
            aliases = {}
            if former_username:
                former_username = former_username.lower()
                if (not names or not INSTAGRAM_USERNAME.fullmatch(former_username)
                        or former_username in (".", "..", username)):
                    raise ValueError("The confirmed rename does not match the signed-in profile")
                names = (former_username, username)
                aliases[former_username] = now
            sources = legacy_sources(memory, names, previous_username)
            if former_username and former_username not in sources:
                raise ValueError("The confirmed former username has no unclaimed history in this profile")
            owner = {"username": username, "former_usernames": aliases, "legacy_usernames": list(sources)}
            if not sources:
                # A brand-new account: only answer mentions from this first run onward.
                # Accounts with imported history keep catching up on what they missed.
                owner["watch_from"] = now
            # Startup group discovery may already have created this folder for chats, so fill it in place.
            # account.json is written last: until it exists, the next run repeats this import.
            # The old files remain available as a backup.
            self.root.mkdir(parents=True, exist_ok=True)
            import_legacy(sources.values(), self.root)
            write_json(owner_file, owner)
        elif former_username and former_username.lower() not in owner["legacy_usernames"]:
            raise ValueError("This account already has ID-based history. Its legacy rename needs review")
        if owner["username"] != username:
            owner["former_usernames"][owner["username"]] = now
            owner["former_usernames"].pop(username, None)
            owner["username"] = username
            write_json(owner_file, owner)
        self.former_usernames = {name: datetime.fromisoformat(cutoff)
                                 for name, cutoff in owner["former_usernames"].items()}
        self.watch_from = datetime.fromisoformat(owner["watch_from"]) if owner.get("watch_from") else None
        self.state = self.root / "state" / "processed_mentions.json"
        self.journal = self.state.with_name("pending.json")
        self.processed = set(read_json(self.state, []))
        self.recover()

    def before_start(self, mention):
        # True for a mention sent before Babu started watching this account.
        return self.watch_from is not None and mention.time < self.watch_from

    def former_usernames_for(self, mention):
        # Only use an old handle for a notification belonging to this account from before the rename was seen.
        if not mention.key or mention.key[0] != "notifications":
            return ()
        return tuple(name for name, cutoff in self.former_usernames.items() if mention.time < cutoff)

    def folder(self, sender):
        if not INSTAGRAM_USERNAME.fullmatch(sender) or sender in (".", ".."):
            raise ValueError("Missing a verified Instagram username")
        return self.root / "users" / sender.lower()

    def recover(self):
        # One persistent Chromium session owns the profile. Replay an interrupted
        # commit before handling another mention so facts and receipts agree.
        pending = read_json(self.journal, None)
        if pending is None:
            return
        folder = self.folder(pending["sender"])
        for scope, contents in pending["files"].items():
            if scope not in ("core", "general"):
                raise ValueError("Invalid pending memory file")
            write_json(folder / f"{scope}.json", contents)
        self.processed.add(pending["id"])
        write_json(self.state, sorted(self.processed))
        self.journal.unlink()

    def prune(self, now):
        self.recover()
        for path in (self.root / "users").glob("*/general.json"):
            records = read_json(path, {})
            live = {k: v for k, v in records.items() if datetime.fromisoformat(v["expires_at"]) > now}
            if len(live) != len(records):
                write_json(path, live)

    def load(self, sender):
        folder = self.folder(sender)
        return {scope: read_json(folder / f"{scope}.json", {}) for scope in ("core", "general")}

    def apply(self, receipt, sender, result, mention_time, now):
        validate(result)
        self.recover()
        if receipt in self.processed:
            return []
        files = self.load(sender)
        before = {scope: dict(values) for scope, values in files.items()}
        expiry = mention_time + timedelta(hours=24)
        for change in result["memory_changes"]:
            scope, key = change["scope"], change["key"]
            records = files[scope]
            if change["op"] == "delete":
                records.pop(key, None)
            elif scope == "core":
                records[key] = change["value"].strip()
            elif expiry > now:
                records[key] = {"value": change["value"].strip(), "expires_at": expiry.isoformat()}
        updates = {}
        report = []
        for scope, records in files.items():
            if records == before[scope]:
                continue
            updates[scope] = records
            for key in sorted(records.keys() | before[scope].keys()):
                if records.get(key) == before[scope].get(key):
                    continue
                if key not in records:
                    report.append(f"Deleted {scope}.{key}")
                else:
                    value = records[key] if scope == "core" else records[key]["value"]
                    verb = "Updated" if key in before[scope] else "Added"
                    report.append(f"{verb} {scope}.{key} = {value}")
        write_json(self.journal, {"id": receipt, "sender": sender, "files": updates})
        self.recover()
        return report
