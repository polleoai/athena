"""#252: URL spellings of one source canonicalize to one URL.

kb lint compares canonical forms of a wiki page's url: and its raw's
source:. After the 11-26 --fix-urls run, 6 pages still showed "URL mismatch"
for spellings that name the same source:

  * a bare host with and without its root "/" (blog.langchain.com, maya1.org,
    sentra.app, unpromptedcon.org). The canonical root path is "/": most raws
    (which are never rewritten) and url-resolved.tsv rows already spell it so.
  * an X handle in two cases (X handles are case-insensitive; the status id
    is the post).
  * a YouTube watch URL with and without &t= (a start time into the same
    video, not another source).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "bin" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

from url_canonical import canonicalize  # noqa: E402

SAME = [
    ("https://blog.langchain.com", "https://blog.langchain.com/", "https://blog.langchain.com/"),
    ("https://maya1.org", "https://www.maya1.org/", "https://maya1.org/"),
    ("https://example.org?utm_source=x", "https://example.org/", "https://example.org/"),
    ("https://x.com/jwhumanfrontier/status/2050482771986895351",
     "https://x.com/JWHumanFrontier/status/2050482771986895351",
     "https://x.com/jwhumanfrontier/status/2050482771986895351"),
    ("https://twitter.com/SomeOne/status/1/photo/2", "https://twitter.com/someone/status/1",
     "https://twitter.com/someone/status/1"),
    ("https://x.com/JWHumanFrontier", "https://x.com/jwhumanfrontier", "https://x.com/jwhumanfrontier"),
    ("https://youtube.com/watch?v=0hM2SkHZ2UU", "https://www.youtube.com/watch?v=0hM2SkHZ2UU&t=672s",
     "https://youtube.com/watch?v=0hM2SkHZ2UU"),
    ("https://youtu.be/0hM2SkHZ2UU?t=30", "https://youtu.be/0hM2SkHZ2UU", "https://youtu.be/0hM2SkHZ2UU"),
]

DIFFERENT = [
    # A path's case is the site's business outside X handles.
    ("https://example.org/Page", "https://example.org/page"),
    # A playlist is not the video.
    ("https://youtube.com/watch?v=a&list=PL1", "https://youtube.com/watch?v=a"),
    # Two posts by one handle.
    ("https://x.com/a/status/1", "https://x.com/a/status/2"),
]


class SameSource(unittest.TestCase):
    def test_spellings_of_one_source_are_one_url(self):
        for a, b, want in SAME:
            with self.subTest(a=a, b=b):
                self.assertEqual(canonicalize(a).url, want)
                self.assertEqual(canonicalize(b).url, want)

    def test_idempotent(self):
        for a, b, _ in SAME:
            for u in (a, b):
                with self.subTest(u=u):
                    once = canonicalize(u).url
                    self.assertEqual(canonicalize(once).url, once)

    def test_different_sources_stay_different(self):
        for a, b in DIFFERENT:
            with self.subTest(a=a, b=b):
                self.assertNotEqual(canonicalize(a).url, canonicalize(b).url)

    def test_x_reserved_routes_keep_their_shape(self):
        # Lowercasing a handle must not touch the rest of the path.
        self.assertEqual(canonicalize("https://x.com/i/web/status/123").url, "https://x.com/i/web/status/123")


if __name__ == "__main__":
    unittest.main()
