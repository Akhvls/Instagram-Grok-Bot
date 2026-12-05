"""Checks account memory (instagram/modes/tools/memory.py), including the first-run start date."""
import json
import unittest
from datetime import datetime, timedelta

from instagram.modes.tools.memory import ProfileMemory, event_id, read_json, validate, write_json
from instagram.modes.tools.mention import Mention
from tests.helpers import TempFolder


def mention(time, key=("notifications", "x")):
    return Mention(key, "alex", "hi", time)


class Validate(unittest.TestCase):
    def test_good_answers(self):
        validate({"reply": "Hi", "memory_changes": []})
        validate({"reply": "Hi", "memory_changes": [
            {"op": "set", "scope": "core", "key": "tone", "value": "casual"},
            {"op": "delete", "scope": "general", "key": "trip"}]})

    def test_bad_answers(self):
        for bad in ([], {"reply": "Hi"}, {"reply": "", "memory_changes": []},
                    {"reply": "Hi", "memory_changes": {}, },
                    {"reply": "Hi", "memory_changes": [], "extra": 1},
                    {"reply": "Hi", "memory_changes": [{"op": "set", "scope": "core", "key": "tone"}]},
                    {"reply": "Hi", "memory_changes": [{"op": "set", "scope": "secret", "key": "a", "value": "b"}]},
                    {"reply": "Hi", "memory_changes": [{"op": "set", "scope": "core", "key": "../x", "value": "b"}]},
                    {"reply": "Hi", "memory_changes": [{"op": "drop", "scope": "core", "key": "a"}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(bad)


class Files(TempFolder):
    def test_write_then_read(self):
        path = self.tmp / "a" / "b.json"
        write_json(path, {"emoji": "🙂"})
        self.assertEqual(read_json(path, None), {"emoji": "🙂"})
        self.assertFalse(path.with_suffix(".tmp").exists())

    def test_missing_file_default(self):
        self.assertEqual(read_json(self.tmp / "none.json", []), [])

    def test_event_id_is_stable(self):
        self.assertEqual(event_id(("direct", "/direct/t/1/", "m")), event_id(["direct", "/direct/t/1/", "m"]))
        self.assertNotEqual(event_id(("a",)), event_id(("b",)))


class FirstRun(TempFolder):
    def test_new_account_ignores_older_mentions(self):
        memory = ProfileMemory(self.tmp, "123", "Babu")
        self.assertIsNotNone(memory.watch_from)
        self.assertTrue(memory.before_start(mention(memory.watch_from - timedelta(minutes=1))))
        self.assertFalse(memory.before_start(mention(memory.watch_from + timedelta(seconds=1))))

    def test_start_date_survives_restarts(self):
        first = ProfileMemory(self.tmp, "123", "babu").watch_from
        self.assertEqual(ProfileMemory(self.tmp, "123", "babu").watch_from, first)

    def test_existing_chat_folder_from_group_discovery(self):
        # Startup group discovery can create the account folder before account.json exists.
        (self.tmp / "memory" / "account-ids" / "123" / "chats" / "9").mkdir(parents=True)
        memory = ProfileMemory(self.tmp, "123", "babu")
        self.assertTrue((memory.root / "account.json").exists())
        self.assertTrue((memory.root / "chats" / "9").is_dir())

    def test_imported_history_keeps_catching_up(self):
        legacy = self.tmp / "memory" / "state"
        write_json(legacy / "processed_mentions.json", ["old"])
        write_json(self.tmp / "memory" / "account.json", "babu")
        memory = ProfileMemory(self.tmp, "123", "babu", "babu")
        self.assertIsNone(memory.watch_from)
        self.assertFalse(memory.before_start(mention(datetime(2000, 1, 1).astimezone())))
        self.assertIn("old", memory.processed)

    def test_rename_is_remembered(self):
        ProfileMemory(self.tmp, "123", "babu")
        memory = ProfileMemory(self.tmp, "123", "newbabu")
        self.assertIn("babu", memory.former_usernames)
        owner = json.loads((memory.root / "account.json").read_text())
        self.assertEqual(owner["username"], "newbabu")

    def test_account_id_must_be_numeric(self):
        for bad in ("", "abc", "../1", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ProfileMemory(self.tmp, bad, "babu")


class Apply(TempFolder):
    def setUp(self):
        super().setUp()
        self.memory = ProfileMemory(self.tmp, "123", "babu")
        self.now = datetime.now().astimezone()

    def test_set_and_delete(self):
        report = self.memory.apply("r1", "Alex", {"reply": "ok", "memory_changes": [
            {"op": "set", "scope": "core", "key": "tone", "value": " casual "},
            {"op": "set", "scope": "general", "key": "trip", "value": "Paris"}]}, self.now, self.now)
        self.assertEqual(report, ["Added core.tone = casual", "Added general.trip = Paris"])
        saved = self.memory.load("alex")
        self.assertEqual(saved["core"], {"tone": "casual"})
        self.assertEqual(saved["general"]["trip"]["value"], "Paris")
        self.assertIn("r1", self.memory.processed)
        report = self.memory.apply("r2", "alex", {"reply": "ok", "memory_changes": [
            {"op": "delete", "scope": "core", "key": "tone"}]}, self.now, self.now)
        self.assertEqual(report, ["Deleted core.tone"])

    def test_same_receipt_applies_once(self):
        change = {"reply": "ok", "memory_changes": [{"op": "set", "scope": "core", "key": "a", "value": "1"}]}
        self.memory.apply("r1", "alex", change, self.now, self.now)
        self.assertEqual(self.memory.apply("r1", "alex", change, self.now, self.now), [])

    def test_expired_general_memory_is_not_saved_or_kept(self):
        old = self.now - timedelta(days=2)
        self.memory.apply("r1", "alex", {"reply": "ok", "memory_changes": [
            {"op": "set", "scope": "general", "key": "trip", "value": "Paris"}]}, old, self.now)
        self.assertEqual(self.memory.load("alex")["general"], {})
        self.memory.apply("r2", "alex", {"reply": "ok", "memory_changes": [
            {"op": "set", "scope": "general", "key": "trip", "value": "Rome"}]}, self.now, self.now)
        self.memory.prune(self.now + timedelta(days=2))
        self.assertEqual(self.memory.load("alex")["general"], {})

    def test_interrupted_save_is_finished_on_restart(self):
        write_json(self.memory.journal, {"id": "r9", "sender": "alex", "files": {"core": {"tone": "formal"}}})
        memory = ProfileMemory(self.tmp, "123", "babu")
        self.assertIn("r9", memory.processed)
        self.assertEqual(memory.load("alex")["core"], {"tone": "formal"})
        self.assertFalse(memory.journal.exists())

    def test_unsafe_usernames(self):
        for bad in ("..", "a/b", "", "x" * 31):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.memory.folder(bad)


if __name__ == "__main__":
    unittest.main()
