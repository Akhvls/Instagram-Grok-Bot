from dataclasses import asdict
from datetime import datetime
from time import time

from .chat_memory import ChatMemory
from .chat_messages import CHAT_KINDS
from .conversations import Conversation
from .memory import REPLY_QUEUE_FILE, event_id, read_json, write_json
from .mention import Mention, threaded_reply_target


class ReplyQueue:
    def __init__(self, memory):
        self.memory = memory
        self.path = memory.root / "state" / REPLY_QUEUE_FILE
        self.jobs = read_json(self.path, {})
        self.observed = {event_id(job["mention"]["key"]) for job in self.jobs.values()}

    def save(self):
        write_json(self.path, self.jobs)

    def discover(self, mention):
        receipt = event_id(mention.identity)
        self.observed.add(event_id(mention.key))
        if receipt in self.jobs:
            return False
        payload = {**asdict(mention), "time": mention.time.isoformat()}
        if mention.kind in CHAT_KINDS:
            payload.update(text="", context=(), chat_title="")
        self.jobs[receipt] = {"mention": payload, "status": "pending"}
        self.save()
        return True

    def has_seen(self, mention):
        return event_id(mention.key) in self.observed

    def watched_comments(self):
        roots = {}
        for job in self.jobs.values():
            if job["status"] not in ("sent", "answered") or job["mention"]["kind"] != "comment":
                continue
            post, root, reply = threaded_reply_target(job.get("reply_permalink", ""))
            original = job["mention"]
            if reply and (post, root) == (original["target"], original.get("parent") or original["item"]):
                roots.setdefault(post, set()).add(root)
        return roots

    @staticmethod
    def mention(job):
        return Mention(**{**job["mention"], "time": datetime.fromisoformat(job["mention"]["time"])})

    def pending(self):
        jobs = ((receipt, job, self.mention(job)) for receipt, job in self.jobs.items()
                if job["status"] in ("pending", "drafted", "sending"))
        return sorted(jobs, key=lambda item: item[2].time)

    def status(self, job, status, **details):
        job.update(status=status, **details)
        if status in ("review", "superseded") and job["mention"]["kind"] in CHAT_KINDS:
            job.pop("draft", None)
            job.pop("result", None)
        self.save()

    def supersede_older_chat_jobs(self):
        # Newest wins per chat: a busy chat's older mentions are covered by
        # the newest reply's context instead of backing up the queue.
        by_target = {}
        for receipt, job, mention in self.pending():
            if mention.kind in CHAT_KINDS and job["status"] in ("pending", "drafted"):
                by_target.setdefault(mention.target, []).append((job, mention))
        superseded = []
        for items in by_target.values():
            if len(items) < 2:
                continue
            newest = max(items, key=lambda item: item[1].time)[0]
            for job, mention in items:
                if job is not newest:
                    self.status(job, "superseded", retry_at=0,
                                reason="Superseded by a newer mention in the same chat")
                    superseded.append(mention)
        return superseded

    def retry(self, job, reason):
        attempts = job.get("attempts", 0) + 1
        delay = min(1800, 60 * 2 ** min(attempts - 1, 5))
        self.status(job, job["status"], attempts=attempts, retry_at=time() + delay, reason=reason)
        return delay

    def recover_memory(self):
        for receipt, job in self.jobs.items():
            if job["status"] != "sent" or "result" not in job:
                continue
            mention = self.mention(job)
            if mention.kind in CHAT_KINDS:
                ChatMemory(self.memory.root, mention).posted(job["draft"], used_provider=not job.get("local_command"))
                del job["draft"]
            elif not job.get("local_command"):
                if mention.kind in ("comment", "caption"):
                    Conversation(self.memory, mention).posted(job["draft"], job.get("reply_permalink", ""))
                # Older versions saved a draft's memory before they could post anything.
                if event_id(mention.key) not in self.memory.processed:
                    self.memory.apply(receipt, mention.sender, job["result"], mention.time, datetime.now().astimezone())
            del job["result"]
            self.save()
