"""Checks the saved reply queue (instagram/modes/tools/reply_queue.py)."""
from datetime import timedelta
from time import time
from unittest import mock

from instagram.modes.tools.memory import ProfileMemory
from instagram.modes.tools.mention import Mention
from instagram.modes.tools.reply_queue import ReplyQueue
from tests.helpers import NOW, TempFolder


def chat(item, minutes_ago=0, kind="direct"):
    target = "/direct/t/555/"
    return Mention((kind, target, item), "alex", "hi", NOW - timedelta(minutes=minutes_ago), kind, target, item)


class Queue(TempFolder):
    def setUp(self):
        super().setUp()
        self.memory = ProfileMemory(self.tmp, "123", "babu")

    def test_each_message_is_queued_once_and_survives_restart(self):
        queue = ReplyQueue(self.memory)
        self.assertTrue(queue.discover(chat("m1")))
        self.assertFalse(queue.discover(chat("m1")))
        again = ReplyQueue(self.memory)
        self.assertTrue(again.has_seen(chat("m1")))
        self.assertEqual(len(again.pending()), 1)

    def test_chat_text_is_not_stored_in_the_queue(self):
        queue = ReplyQueue(self.memory)
        queue.discover(chat("m1"))
        (job,) = queue.jobs.values()
        self.assertEqual(job["mention"]["text"], "")

    def test_oldest_first(self):
        queue = ReplyQueue(self.memory)
        queue.discover(chat("new", 1))
        queue.discover(chat("old", 9))
        self.assertEqual([mention.item for _, _, mention in queue.pending()], ["old", "new"])

    def test_retry_backs_off_up_to_30_minutes(self):
        queue = ReplyQueue(self.memory)
        queue.discover(chat("m1"))
        (job,) = queue.jobs.values()
        delays = [queue.retry(job, "Perplexity is busy") for _ in range(8)]
        self.assertEqual(delays, [60, 120, 240, 480, 960, 1800, 1800, 1800])
        self.assertEqual(job["reason"], "Perplexity is busy")
        self.assertGreater(job["retry_at"], time())

    def test_newest_chat_mention_supersedes_older_ones(self):
        queue = ReplyQueue(self.memory)
        queue.discover(chat("old", 9))
        queue.discover(chat("new", 1))
        superseded = queue.supersede_older_chat_jobs()
        self.assertEqual([mention.item for mention in superseded], ["old"])
        self.assertEqual([mention.item for _, _, mention in queue.pending()], ["new"])

    def test_review_drops_saved_chat_answer(self):
        queue = ReplyQueue(self.memory)
        queue.discover(chat("m1"))
        (job,) = queue.jobs.values()
        queue.status(job, "drafted", draft="x", result={"reply": "x"})
        queue.status(job, "review", reason="check it")
        self.assertNotIn("draft", job)
        self.assertEqual(queue.pending(), [])
