"""Checks for how Babu reads and trusts AI answers (instagram/modes/tools/providers.py)."""
import unittest

from instagram.modes.tools.providers import (EvidenceMismatch, PrivateQuestion, comparable, guest_payload,
                                             response_json, validate_draft, validate_sources, verify_evidence)

# Captured on Dec 4, 2026: Babu's page reader put a space before "–born" because "South African" is a link.
# Perplexity quoted the page correctly, and the old exact comparison wrongly rejected it.
BRITANNICA = {
    "url": "https://www.britannica.com/money/Elon-Musk",
    "excerpt": "Elon Musk founded SpaceX in 2002 and became Tesla’s CEO in 2008, helping reshape the aerospace "
               "and electric vehicle industries. Elon Musk is a South African –born American entrepreneur who "
               "cofounded the electronic payment firm PayPal and formed SpaceX , maker of launch vehicles and spacecraft .",
}


def answer(*evidence, reply="Elon Musk runs Tesla and SpaceX."):
    return {"reply": reply, "evidence": list(evidence)}


class VerifyEvidence(unittest.TestCase):
    def test_link_spacing_regression(self):
        verify_evidence(answer({"url": BRITANNICA["url"], "quote": "Elon Musk is a South African–born American "
                                "entrepreneur who cofounded the electronic payment firm PayPal and formed SpaceX"}),
                        [BRITANNICA])

    def test_space_before_comma_on_page(self):
        verify_evidence(answer({"url": BRITANNICA["url"], "quote": "formed SpaceX, maker of launch vehicles"}),
                        [BRITANNICA])

    def test_curly_and_straight_apostrophes_match(self):
        verify_evidence(answer({"url": BRITANNICA["url"], "quote": "became Tesla's CEO in 2008"}), [BRITANNICA])

    def test_dash_styles_match(self):
        source = {"url": "https://example.com/a", "excerpt": "The bridge opened in 1932 — after six years of work."}
        verify_evidence(answer({"url": source["url"], "quote": "opened in 1932 - after six years"}), [source])

    def test_trailing_slash_and_fragment_are_the_same_page(self):
        verify_evidence(answer({"url": BRITANNICA["url"] + "/#early-life", "quote": "founded SpaceX in 2002"}),
                        [BRITANNICA])

    def test_single_evidence_object_is_accepted(self):
        verify_evidence({"reply": "Yes.", "evidence": {"url": BRITANNICA["url"], "quote": "founded SpaceX in 2002"}},
                        [BRITANNICA])

    def test_made_up_quote_still_fails(self):
        with self.assertRaises(EvidenceMismatch) as caught:
            verify_evidence(answer({"url": BRITANNICA["url"], "quote": "Elon Musk founded SpaceX in 1999"}),
                            [BRITANNICA])
        self.assertIn("not found on the cited source page", str(caught.exception))
        self.assertIn("founded SpaceX in 1999", str(caught.exception))
        self.assertEqual(caught.exception.quote, "Elon Musk founded SpaceX in 1999")

    def test_reordered_words_fail(self):
        with self.assertRaises(EvidenceMismatch):
            verify_evidence(answer({"url": BRITANNICA["url"], "quote": "SpaceX founded Elon Musk in 2002"}),
                            [BRITANNICA])

    def test_every_quote_must_match(self):
        with self.assertRaises(EvidenceMismatch):
            verify_evidence(answer({"url": BRITANNICA["url"], "quote": "founded SpaceX in 2002"},
                                   {"url": BRITANNICA["url"], "quote": "Musk was born on the Moon"}), [BRITANNICA])

    def test_quote_from_a_page_babu_did_not_read(self):
        with self.assertRaises(EvidenceMismatch) as caught:
            verify_evidence(answer({"url": "https://example.com/other", "quote": "founded SpaceX in 2002"}),
                            [BRITANNICA])
        self.assertIn("didn't read", str(caught.exception))

    def test_quote_must_come_from_the_cited_page(self):
        other = {"url": "https://example.com/other", "excerpt": "Nothing about rockets here at all."}
        with self.assertRaises(EvidenceMismatch):
            verify_evidence(answer({"url": other["url"], "quote": "founded SpaceX in 2002"}), [BRITANNICA, other])

    def test_short_quote_fails(self):
        with self.assertRaises(EvidenceMismatch):
            verify_evidence(answer({"url": BRITANNICA["url"], "quote": "SpaceX"}), [BRITANNICA])

    def test_missing_or_broken_evidence(self):
        for result in ({"reply": "Hi"}, answer(), answer("text"), answer({"url": BRITANNICA["url"]})):
            with self.subTest(result=result), self.assertRaises(ValueError):
                verify_evidence(result, [BRITANNICA])

    def test_empty_reply_fails(self):
        with self.assertRaises(ValueError):
            verify_evidence(answer({"url": BRITANNICA["url"], "quote": "founded SpaceX in 2002"}, reply=" "),
                            [BRITANNICA])

    def test_comparable(self):
        self.assertEqual(comparable("South African –born"), comparable("south african-born"))
        self.assertEqual(comparable("“Hi”…"), comparable('"hi"...'))
        self.assertNotEqual(comparable("1932"), comparable("1923"))


class ResponseJson(unittest.TestCase):
    def test_plain_answer(self):
        self.assertEqual(response_json('{"request_id":"abc","reply":"Hi"}', "abc"), {"reply": "Hi"})

    def test_answer_with_code_block_label(self):
        # Perplexity's copy of a fenced block can start with the word "json".
        self.assertEqual(response_json('json\n{"request_id":"abc","urls":["https://a.com"]}', "abc"),
                         {"urls": ["https://a.com"]})

    def test_text_around_the_json(self):
        text = 'Sure! Here it is: {"request_id":"abc","reply":"Hi","memory_changes":[]} Thanks.'
        self.assertEqual(response_json(text, "abc"), {"reply": "Hi", "memory_changes": []})

    def test_other_request_is_ignored(self):
        self.assertIsNone(response_json('{"request_id":"other","reply":"Hi"} abc', "abc"))

    def test_broken_json(self):
        self.assertIsNone(response_json('{"request_id":"abc","reply":"unclosed}', "abc"))

    def test_request_id_missing(self):
        self.assertIsNone(response_json('{"reply":"Hi"}', "abc"))

    def test_oversized_answer(self):
        self.assertIsNone(response_json('{"request_id":"abc","reply":"' + "x" * 15000 + '"}', "abc"))

    def test_picks_matching_object_among_several(self):
        text = '{"request_id":"old","reply":"A"} {"request_id":"abc","reply":"B"}'
        self.assertEqual(response_json(text, "abc"), {"reply": "B"})


class Validators(unittest.TestCase):
    def test_draft(self):
        validate_draft({"reply": "Hi", "memory_changes": [], "needs_sources": False})
        for bad in ({"reply": "Hi", "memory_changes": []},
                    {"reply": "Hi", "memory_changes": [], "needs_sources": "yes"},
                    {"reply": "", "memory_changes": [], "needs_sources": False}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_draft(bad)

    def test_sources(self):
        validate_sources({"urls": ["https://a.com"]})
        for bad in ({}, {"urls": []}, {"urls": ["a"] * 5}, {"urls": [1]}, {"urls": "https://a.com"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_sources(bad)


class GuestPayload(unittest.TestCase):
    def test_removes_tags_and_keeps_known_preferences(self):
        payload = guest_payload("@chaprib0t what is 2+2", {"core": {"tone": "Casual", "language": "klingon"}})
        self.assertEqual(payload, {"question": "what is 2+2", "preferences": {"tone": "casual"}})

    def test_private_details_are_kept_local(self):
        for text in ("my password is hunter2", "email me at a@b.com", "call 555 123 4567", "see https://x.com"):
            with self.subTest(text=text), self.assertRaises(PrivateQuestion):
                guest_payload(text, {"core": {}})

    def test_too_long(self):
        with self.assertRaises(PrivateQuestion):
            guest_payload("a" * 1601, {"core": {}})


if __name__ == "__main__":
    unittest.main()
