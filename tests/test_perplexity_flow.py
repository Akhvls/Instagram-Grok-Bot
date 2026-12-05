"""Checks Perplexity's answer steps without a browser by standing in for each request."""
import io
import unittest
from contextlib import redirect_stdout

from instagram.modes.tools.perplexity import Perplexity, chat_url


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


def run(answers, draft):
    provider = FakePerplexity(answers)
    turn = {"id": "t1", "draft": draft}
    with redirect_stdout(io.StringIO()):
        result = provider.finish_answer(None, None, turn, False, chat=True)
    return result, [request for request, _ in provider.asked]


class FinishAnswer(unittest.TestCase):
    def test_no_sources_needed_uses_the_draft(self):
        result, asked = run({}, {"reply": "Hey!", "memory_changes": [], "needs_sources": False})
        self.assertEqual(result["reply"], "Hey!")
        self.assertEqual(asked, [])

    def test_sources_needed_asks_perplexity_to_verify_directly(self):
        # The bot never fetches source pages itself: direct fetches to
        # arbitrary domains demand per-site approvals and stall the queue.
        result, asked = run({"_verified": {"reply": "Spiders have eight legs.", "memory_changes": []}},
                            {"reply": "Claim: legs", "memory_changes": [], "needs_sources": True})
        self.assertEqual(result["reply"], "Spiders have eight legs.")
        self.assertEqual(asked, ["_verified"])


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
