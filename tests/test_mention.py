"""Checks Instagram link and time parsing (instagram/modes/tools/mention.py)."""
import unittest
from datetime import datetime, timedelta

from instagram.modes.tools.mention import Mention, mention_time, post_target, threaded_reply_target


class Links(unittest.TestCase):
    def test_post_target(self):
        self.assertEqual(post_target("https://www.instagram.com/p/AbC_1-/"), ("/p/AbC_1-/", ""))
        self.assertEqual(post_target("/reel/xyz/c/123/"), ("/reel/xyz/", "123"))
        self.assertEqual(post_target("/p/xyz/?comment_id=456"), ("/p/xyz/", "456"))
        self.assertEqual(post_target("/p/xyz/?comment_id=4a6"), ("/p/xyz/", ""))
        for bad in ("https://evil.com/p/xyz/", "http://www.instagram.com/p/xyz/", "/stories/xyz/", "/p/"):
            with self.subTest(bad=bad):
                self.assertEqual(post_target(bad), ("", ""))

    def test_threaded_reply_target(self):
        self.assertEqual(threaded_reply_target("https://www.instagram.com/p/xyz/c/1/r/2/"), ("/p/xyz/", "1", "2"))
        self.assertEqual(threaded_reply_target("/p/xyz/c/1/"), ("", "", ""))
        self.assertEqual(threaded_reply_target("https://evil.com/p/xyz/c/1/r/2/"), ("", "", ""))


class Times(unittest.TestCase):
    def close_to(self, value, expected):
        self.assertLess(abs((value - expected).total_seconds()), 5)

    def test_exact_timestamps(self):
        self.assertEqual(mention_time("1700000000").timestamp(), 1700000000)
        self.assertEqual(mention_time("2026-12-04T10:00:00+00:00").isoformat()[:4], "2026")

    def test_relative_ages(self):
        now = datetime.now().astimezone()
        self.close_to(mention_time(age="5m"), now - timedelta(minutes=5))
        self.close_to(mention_time(age="2 hours ago"), now - timedelta(hours=2))
        self.close_to(mention_time(age="1w"), now - timedelta(weeks=1))
        self.close_to(mention_time(age="3mo"), now - timedelta(days=90))

    def test_dates(self):
        self.assertEqual(mention_time(age="Jan 2, 2024").date().isoformat(), "2024-01-02")
        self.assertLessEqual(mention_time(age="Dec 31").date(), datetime.now().date())

    def test_unknown_time_means_now(self):
        self.close_to(mention_time("garbage", "whenever"), datetime.now().astimezone())


class Identity(unittest.TestCase):
    def test_identity_needs_all_parts(self):
        now = datetime.now().astimezone()
        self.assertEqual(Mention(("k",), "a", "t", now, "comment", "/p/x/", "1").identity, ("comment", "/p/x/", "1"))
        self.assertIsNone(Mention(("k",), None, "t", now, "comment", "/p/x/", "1").identity)
        self.assertEqual(Mention(("k",), "a", "t", now, item="2", parent="1").root_comment, "1")


if __name__ == "__main__":
    unittest.main()
