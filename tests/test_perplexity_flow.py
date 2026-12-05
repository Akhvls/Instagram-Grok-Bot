"""Checks Perplexity's answer steps without a browser by standing in for each request."""
import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

from instagram.modes.tools import perplexity
from instagram.modes.tools.perplexity import Perplexity, chat_url
from instagram.modes.tools.providers import EvidenceMismatch, ProviderUnavailable

PAGE = {"url": "https://example.com/spiders", "excerpt": "Spiders have eight legs and two main body parts."}
GOOD = {"reply": "Spiders have eight legs.", "evidence": [{"url": PAGE["url"], "quote": "Spiders have eight legs"}]}
BAD = {"reply": "Spiders have ten legs.", "evidence": [{"url": PAGE["url"], "quote": "Spiders have ten legs"}]}


class FakePerplexity(Perplexity):
    """Answers each request ID from a script instead of a live chat, and records what was asked."""

    def __init__(self, answers):
        super().__init__(chromium=None)
        self.answers = answers
        self.asked = []

    def ask(self, page, conversation, request_id, instruction, payload, validate, *, turn):
        self.asked.append((request_id.removeprefix("t1"), instruction))
        result = self.answers[request_id.removeprefix("t1")]
        validate(result)
        return result


def run(answers, draft, sources=(PAGE,)):
    provider = FakePerplexity(answers)
    turn = {"id": "t1", "draft": draft}
    with mock.patch.object(perplexity, "read_sources", return_value=list(sources)), redirect_stdout(io.StringIO()):
        result = provider.finish_answer(None, None, turn, False, chat=True)
    return result, [request for request, _ in provider.asked]


class FinishAnswer(unittest.TestCase):
    def test_no_sources_needed_uses_the_draft(self):
        result, asked = run({}, {"reply": "Hey!", "memory_changes": [], "needs_sources": False})
        self.assertEqual(result["reply"], "Hey!")
        self.assertEqual(asked, [])

    def test_checked_answer(self):
        result, asked = run({"_sources": {"urls": [PAGE["url"]]}, "_verified": GOOD},
                            {"reply": "Claim: legs", "memory_changes": [], "needs_sources": True})
        self.assertEqual(result["reply"], "Spiders have eight legs.")
        self.assertEqual(asked, ["_sources", "_verified"])

    def test_wrong_quote_gets_one_exact_requote(self):
        result, asked = run({"_sources": {"urls": [PAGE["url"]]}, "_verified": BAD, "_requote": GOOD},
                            {"reply": "Claim: legs", "memory_changes": [], "needs_sources": True})
        self.assertEqual(result["reply"], "Spiders have eight legs.")
        self.assertEqual(asked, ["_sources", "_verified", "_requote"])

    def test_requote_names_the_bad_quote(self):
        provider = FakePerplexity({"_sources": {"urls": [PAGE["url"]]}, "_verified": BAD, "_requote": GOOD})
        with mock.patch.object(perplexity, "read_sources", return_value=[PAGE]), redirect_stdout(io.StringIO()):
            provider.finish_answer(None, None, {"id": "t1", "draft": {"reply": "x", "memory_changes": [],
                                                                      "needs_sources": True}}, False, chat=True)
        self.assertIn('"Spiders have ten legs"', provider.asked[-1][1])
        self.assertIn("t1_verified", provider.asked[-1][1])

    def test_second_wrong_quote_stops(self):
        with self.assertRaises(EvidenceMismatch):
            run({"_sources": {"urls": [PAGE["url"]]}, "_verified": BAD, "_requote": BAD},
                {"reply": "x", "memory_changes": [], "needs_sources": True})

    def test_unreadable_sources(self):
        # Unreadable sources must not stall the unattended queue: the draft is sent.
        result, asked = run({"_sources": {"urls": [PAGE["url"]]}}, {"reply": "x", "memory_changes": [], "needs_sources": True},
                            sources=())
        self.assertEqual(result, {"reply": "x", "memory_changes": []})
        self.assertEqual(asked, ["_sources"])


class ChatUrl(unittest.TestCase):
    def test_accepts_only_perplexity_sessions(self):
        self.assertEqual(chat_url("https://www.perplexity.ai/session/abc-123/"),
                         "https://www.perplexity.ai/session/abc-123")
        for bad in ("http://www.perplexity.ai/session/abc", "https://perplexity.ai/session/abc",
                    "https://www.perplexity.ai/search/abc", "https://evil.com/session/abc", ""):
            with self.subTest(url=bad):
                self.assertEqual(chat_url(bad), "")


if __name__ == "__main__":
    unittest.main()
