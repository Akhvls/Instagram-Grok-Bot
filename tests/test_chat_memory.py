"""Checks per-chat temporary memory (instagram/modes/tools/chat_memory.py)."""
import json
import unittest
from datetime import timedelta

from instagram.modes.tools.chat_memory import (ChatMemory, TEMPORARY_FILE, chat_folder, read_period, remember_group,
                                               validate_summary)
from instagram.modes.tools.mention import Mention
from tests.helpers import NOW, TempFolder

TARGET = "/direct/t/555/"


def mention(item, text, minutes_ago=0, context=()):
    time = NOW - timedelta(minutes=minutes_ago)
    return Mention(("group", TARGET, item), "mary", text, time, "group", TARGET, item, context=tuple(context))


def context_entry(item, text, minutes_ago, quoted=False):
    return {"id": item, "sender": "bob", "text": text,
            "time": (NOW - timedelta(minutes=minutes_ago)).isoformat(), "quoted": quoted}


class Folders(TempFolder):
    def test_only_real_conversation_paths(self):
        self.assertEqual(chat_folder(self.tmp, TARGET), self.tmp / "chats" / "555")
        for bad in ("/direct/t/../", "/p/abc/", "/direct/t/a/b/"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                chat_folder(self.tmp, bad)

    def test_remember_group(self):
        self.assertTrue(remember_group(self.tmp, TARGET, "Friends"))
        self.assertFalse(remember_group(self.tmp, TARGET, "Friends"))
        self.assertFalse(remember_group(self.tmp, TARGET, "Renamed"))
        saved = json.loads((self.tmp / "chats" / "555" / "chat.json").read_text())
        self.assertEqual(saved, {"kind": "group", "title": "Renamed"})


class Capture(TempFolder):
    def test_saves_turn_and_shareable_context(self):
        memory = ChatMemory(self.tmp, mention("m2", "@babu is it healthy?", context=[
            context_entry("m1", "pizza tonight?", 3, quoted=True),
            context_entry("secret", "my password is hunter2", 2)]), now=NOW)
        self.assertTrue(memory.capture())
        turn = memory.turn
        self.assertEqual(turn["context"], ["m1"])
        self.assertEqual(turn["quoted"], "m1")
        payload, included = memory.payload(turn)
        self.assertEqual(payload["message_replied_to"]["text"], "pizza tonight?")
        self.assertEqual(included, ["m1"])
        self.assertIn("members", payload)

    def test_old_mentions_are_not_captured(self):
        self.assertFalse(ChatMemory(self.tmp, mention("m", "hi", minutes_ago=60 * 25), now=NOW).capture())

    def test_period_resets_after_24_hours(self):
        memory = ChatMemory(self.tmp, mention("m1", "hi"), now=NOW)
        memory.capture()
        later = read_period(memory.path, NOW + timedelta(hours=25))
        self.assertEqual(later["turns"], {})
        self.assertTrue(later["cutoff"])

    def test_posted_counts_provider_answers(self):
        memory = ChatMemory(self.tmp, mention("m1", "hi"), now=NOW)
        memory.capture()
        memory.mark_result(memory.turn, "draft", {"reply": "x"})
        memory.posted("Hello!")
        memory.posted("Hello again!")  # A second confirmation is ignored.
        saved = json.loads((memory.folder / TEMPORARY_FILE).read_text())
        self.assertEqual(saved["answered"], 1)
        self.assertNotIn("draft", memory.turn)

    def test_forgetting_the_session_keeps_a_summary(self):
        memory = ChatMemory(self.tmp, mention("m1", "hi"), now=NOW)
        memory.capture()
        memory.remember_chat("https://www.perplexity.ai/session/abc")
        memory.context_sent(["m0"])
        memory.remember_chat("")
        self.assertEqual(memory.data["sent_context"], [])
        self.assertIn("messages", memory.data["summary"])

    def test_rotate(self):
        memory = ChatMemory(self.tmp, mention("m1", "hi"), now=NOW)
        memory.capture()
        memory.rotate("We talked about pizza.")
        self.assertEqual((memory.chat, memory.data["answered"], memory.data["summary"]),
                         ("", 0, "We talked about pizza."))


class Summary(unittest.TestCase):
    def test_validate_summary(self):
        validate_summary({"summary": "Bob asked about pizza."})
        for bad in ({}, {"summary": 3}, {"summary": "x" * 1801}, {"summary": "email a@b.com"},
                    {"summary": "ok", "extra": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_summary(bad)


if __name__ == "__main__":
    unittest.main()
