"""Runs Babu's page-reading code in Patchright's Chromium against saved sample pages (tests/pages/).

These don't contact Instagram or Perplexity. Each sample page is served at the real site's address, so
link checks behave as they do live. If Chromium isn't installed, run: python -m patchright install chromium
"""
import unittest
from datetime import timedelta
from pathlib import Path

from instagram.modes.tools.chat_messages import chat_kind, read_messages, thread_chat_mentions
from instagram.modes.tools.history import scroll_to_newest
from instagram.modes.tools.perplexity import READ_ANSWER, REQUEST_LABEL, Perplexity
from instagram.modes.tools.providers import PERPLEXITY, response_json
from tests.helpers import NOW

PAGES = Path(__file__).with_name("pages")


class SamplePages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from patchright.sync_api import sync_playwright
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True)
        except Exception as error:
            cls.playwright.stop()
            raise unittest.SkipTest(f"Patchright's Chromium could not start: {error}")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def open(self, name, url):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        page = context.new_page()
        html = (PAGES / name).read_text(encoding="utf-8")
        page.route(url, lambda route: route.fulfill(body=html, content_type="text/html"))
        page.goto(url)
        return page


class PerplexityPage(SamplePages):
    def setUp(self):
        self.page = self.open("perplexity_chat.html", "https://www.perplexity.ai/session/sample")
        self.answers = self.page.locator(PERPLEXITY.answer_selector).filter(visible=True)

    def read(self, request_id):
        return self.answers.evaluate_all(READ_ANSWER, {"requestId": request_id, "label": REQUEST_LABEL,
                                                       "marker": Perplexity.request_marker(request_id)})

    def test_reads_each_answer_by_request(self):
        sources = self.read("t1_sources")
        self.assertTrue(sources["finished"])
        self.assertEqual(response_json(sources["raw"], "t1_sources"), {"urls": ["https://example.com/a"]})
        verified = self.read("t1_verified")
        self.assertFalse(verified["finished"])
        # The raw text has a line break inside a string, which isn't valid JSON. Babu falls back to the
        # rendered text, where the browser has turned it into a space.
        self.assertIsNone(response_json(verified["raw"], "t1_verified"))
        self.assertEqual(response_json(verified["rendered"], "t1_verified")["reply"], "Spiders have eight legs.")

    def test_unknown_request(self):
        self.assertIsNone(self.read("t1_requote"))

    def test_unsent_draft_does_not_count_as_sent(self):
        provider = Perplexity(None)
        self.assertTrue(provider.request_visible(self.page, "t1_verified"))
        self.assertFalse(provider.request_visible(self.page, "t1_requote"))
        self.assertFalse(provider.request_visible(self.page, "t1"))  # IDs must match whole.


class InstagramDm(SamplePages):
    def setUp(self):
        self.page = self.open("instagram_dm.html", "https://www.instagram.com/direct/t/555/")
        self.scope = self.page.get_by_role("main")

    def test_conversation_kind(self):
        self.assertEqual(chat_kind(self.scope), ("direct", "alex"))

    def test_reads_senders_text_tags_and_quotes(self):
        rows = read_messages(self.scope, "babu", now=NOW)
        self.assertEqual([(row.item, row.sender) for row in rows], [("m1", "alex"), ("m2", "babu"), ("m3", "alex")])
        self.assertEqual(rows[2].text, "@babu what time is it")
        self.assertEqual([row.tagged for row in rows], [False, False, True])
        self.assertEqual(rows[2].quote, "hey there")
        self.assertEqual(rows[0].earliest, NOW.replace(hour=9, minute=5))

    def test_inbox_age_dates_the_newest_message(self):
        rows = read_messages(self.scope, "babu", now=NOW, preview=("", "now"), preview_text="@babu what time is it")
        self.assertEqual((rows[-1].earliest, rows[-1].latest), (NOW - timedelta(minutes=1), NOW))

    def test_first_visit_answers_only_the_latest_message(self):
        mentions = list(thread_chat_mentions(self.page, "babu", "", "now", {}, {}, observed_at=NOW,
                                             preview_text="@babu what time is it"))
        self.assertEqual([(m.kind, m.item, m.sender, m.text) for m in mentions],
                         [("direct", "m3", "alex", "@babu what time is it")])

    def test_scroll_to_newest(self):
        log = self.page.locator("#log")
        log.evaluate("box => box.scrollTop = 0")
        scroll_to_newest(self.page.locator('[role="group"]'))
        self.assertGreater(log.evaluate("box => box.scrollTop"), 0)


if __name__ == "__main__":
    unittest.main()
