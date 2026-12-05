"""Checks how Babu turns source pages into text (instagram/modes/tools/research.py). No network is used."""
import unittest
from unittest import mock

from instagram.modes.tools import research
from instagram.modes.tools.research import PageText, read_source, read_sources


def page_text(html):
    parser = PageText()
    parser.feed(html)
    return " ".join(parser.parts)


class Text(unittest.TestCase):
    def test_skips_scripts_menus_and_footers(self):
        text = page_text("<nav>Menu</nav><script>var x=1</script><p>Real <b>words</b></p><footer>Legal</footer>")
        self.assertEqual(text, "Real words")

    def test_nested_hidden_blocks(self):
        self.assertEqual(page_text("<nav><nav>a</nav>b</nav><p>c</p>"), "c")


class UnsafeLinks(unittest.TestCase):
    def test_rejected_before_any_connection(self):
        with mock.patch.object(research, "PublicConnection", side_effect=AssertionError("connected")):
            for url in ("http://example.com/", "https://user@example.com/", "https://example.com:8443/",
                        "ftp://example.com/", "https:///nohost", "https://example.com/" + "a" * 1000):
                with self.subTest(url=url):
                    self.assertIsNone(read_source(url))


class ReadSources(unittest.TestCase):
    def test_one_page_per_site_and_failures_skipped(self):
        pages = {
            "https://a.com/1": {"url": "https://a.com/1", "excerpt": "one"},
            "https://a.com/2": {"url": "https://a.com/2", "excerpt": "two"},
            "https://b.com/": {"url": "https://b.com/", "excerpt": "three"},
        }

        def fake(url):
            if url == "https://down.com/":
                raise OSError("offline")
            return pages.get(url)

        with mock.patch.object(research, "read_source", side_effect=fake):
            found = read_sources(["https://down.com/", "https://a.com/1", "https://a.com/2", "https://a.com/1",
                                  "https://b.com/", "https://missing.com/"])
        self.assertEqual([page["excerpt"] for page in found], ["one", "three"])


if __name__ == "__main__":
    unittest.main()
