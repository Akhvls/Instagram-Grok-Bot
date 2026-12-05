"""Checks DM and group chat timing logic (instagram/modes/tools/chat_messages.py)."""
import unittest
from datetime import timedelta

from instagram.modes.tools.chat_messages import ChatMessage, inbox_time, parse_time, preceding_context, read_messages
from tests.helpers import NOW  # Friday, Dec 4, 2026, 12:00 UTC


class ParseTime(unittest.TestCase):
    def test_exact_formats(self):
        self.assertEqual(parse_time("1764849600", NOW).timestamp(), 1764849600)
        self.assertEqual(parse_time("1764849600000", NOW).timestamp(), 1764849600)
        self.assertEqual(parse_time("2026-12-04T11:00:00+00:00", NOW), NOW - timedelta(hours=1))
        self.assertEqual(parse_time("2026-12-04 11:00:00+00:00", NOW), NOW - timedelta(hours=1))

    def test_clock_dividers(self):
        self.assertEqual(parse_time("11:30 AM", NOW), NOW.replace(hour=11, minute=30))
        self.assertEqual(parse_time("Today 9:05", NOW), NOW.replace(hour=9, minute=5))
        self.assertEqual(parse_time("Yesterday 8:00 PM", NOW), NOW.replace(day=3, hour=20, minute=0))
        self.assertEqual(parse_time("Wed 10:00 AM", NOW), NOW.replace(day=2, hour=10, minute=0))
        # Regression: names containing a capital T were mistaken for the 2026-12-04T10:00 format.
        self.assertEqual(parse_time("Tue 10:00 AM", NOW), NOW.replace(day=1, hour=10, minute=0))
        self.assertEqual(parse_time("Thu 7:15 PM", NOW), NOW.replace(day=3, hour=19, minute=15))
        self.assertEqual(parse_time("Today 9:05 AM", NOW), NOW.replace(hour=9, minute=5))
        self.assertEqual(parse_time("Nov 30, 2026 1:00 PM", NOW), NOW.replace(month=11, day=30, hour=13))

    def test_clock_later_than_now_means_yesterday(self):
        self.assertEqual(parse_time("11:00 PM", NOW), NOW.replace(day=3, hour=23, minute=0))

    def test_future_or_junk(self):
        for value in ("", "Seen", "25:99", "Today 11:00 PM", "not a time"):
            with self.subTest(value=value):
                self.assertIsNone(parse_time(value, NOW))


class InboxTime(unittest.TestCase):
    def test_ranges(self):
        self.assertEqual(inbox_time("", "now", NOW), (NOW - timedelta(minutes=1), NOW))
        self.assertEqual(inbox_time("", "5m", NOW), (NOW - timedelta(minutes=6), NOW - timedelta(minutes=5)))
        self.assertEqual(inbox_time("11:00 AM", "", NOW), (NOW - timedelta(hours=1),) * 2)
        self.assertEqual(inbox_time("", "sometime", NOW), (None, None))


def message(item, sender, text, minutes_ago, *, quote="", attachment=False):
    time = NOW - timedelta(minutes=minutes_ago)
    return ChatMessage(item, sender, text, sender == "babu", attachment, time, time, quote)


class Context(unittest.TestCase):
    def test_uses_last_15_minutes_and_finds_the_quoted_message(self):
        rows = [
            message("old", "mary", "too old", 30),
            message("a", "bob", "pizza tonight?", 10),
            message("b", "babu", "sounds good", 9),
            message("pic", "mary", "", 8, attachment=True),
            message("c", "mary", "@babu is pizza healthy", 1, quote="pizza tonight?"),
        ]
        context = preceding_context(rows, 4, "babu")
        self.assertEqual([entry["id"] for entry in context], ["a", "b"])
        self.assertEqual([entry["sender"] for entry in context], ["bob", "Babu"])
        self.assertEqual([entry["quoted"] for entry in context], [True, False])

    def test_ambiguous_quote_is_not_guessed(self):
        rows = [message("a", "bob", "yes", 3), message("b", "mary", "yes", 2),
                message("c", "amy", "@babu really?", 1, quote="yes")]
        self.assertFalse(any(entry["quoted"] for entry in preceding_context(rows, 2, "babu")))

    def test_undated_trigger_has_no_context(self):
        rows = [message("a", "bob", "hi", 2), ChatMessage("b", "amy", "@babu", True, False, None, None)]
        self.assertEqual(preceding_context(rows, 1, "babu"), ())


class FakeRows:
    def __init__(self, records):
        self.records = records

    def locator(self, _selector):
        return self

    def filter(self, **_kwargs):
        return self

    def evaluate_all(self, _script, _owner):
        return self.records


def record(item, sender, text, mentions=False):
    return {"id": item, "sender": sender, "text": text, "mentions": mentions,
            "attachment": False, "directTime": "", "divider": "", "quote": ""}


class ReadMessages(unittest.TestCase):
    def test_rows_after_previous_observation_are_dated_by_the_observation(self):
        # An unread group chat previews as "N new messages", so no preview or
        # divider bound dates the new rows; the previous observation does.
        scope = FakeRows([record("a", "babu", "earlier reply"),
                          record("b", "amy", "@babu /info", mentions=True)])
        previous = ("a", NOW - timedelta(minutes=5))
        rows = read_messages(scope, "babu", now=NOW, preview=("", "1m"),
                             preview_text="Group 1 new message", previous=previous)
        self.assertEqual(rows[1].earliest, previous[1])
        self.assertEqual(rows[1].latest, NOW)

    def test_rows_after_last_owner_reply_are_dated_when_observation_scrolled_out(self):
        scope = FakeRows([record("x", "babu", "earlier reply"),
                          record("y", "amy", "@babu /info", mentions=True)])
        previous = ("gone", NOW - timedelta(minutes=5))
        rows = read_messages(scope, "babu", now=NOW, preview=("", "1m"),
                             preview_text="Group 1 new message", previous=previous)
        self.assertEqual(rows[1].earliest, previous[1])
        self.assertEqual(rows[1].latest, NOW)


if __name__ == "__main__":
    unittest.main()
