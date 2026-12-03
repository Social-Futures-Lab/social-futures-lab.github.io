#!/usr/bin/env python3
"""Static and structural verification suite for pre-rendered HTML and WebP thumbnails."""

from __future__ import annotations

import argparse
import json
from html.parser import HTMLParser
from pathlib import Path

from PIL import Image

ROUTES = [
    "index.html",
    "research.html",
    "members.html",
    "news.html",
    "resources.html",
    "pub_details.html",
]


class DOMInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.imgs: list[dict[str, str]] = []
        self.links: list[dict[str, str]] = []
        self.scripts: list[dict[str, str]] = []
        self.iframes: list[dict[str, str]] = []
        self.articles: list[dict[str, str]] = []
        self.props: list[tuple[str, dict[str, str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k: (v if v is not None else "") for k, v in attrs}
        if tag == "img":
            self.imgs.append(ad)
        elif tag in ("a", "link"):
            self.links.append(ad)
        elif tag == "script":
            self.scripts.append(ad)
        elif tag == "iframe":
            self.iframes.append(ad)
        elif tag == "article":
            self.articles.append(ad)
        if "property" in ad:
            self.props.append((tag, ad))


def assert_true(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def verify(root: Path) -> None:
    people = json.loads((root / "people.json").read_text(encoding="utf-8"))["member"]
    pubs = json.loads((root / "publications.json").read_text(encoding="utf-8"))["paper"]
    news = json.loads((root / "news.json").read_text(encoding="utf-8"))["news_item"]

    active_people_cnt = sum(1 for m in people if not m.get("alum"))
    people_names = {m["name"].strip() for m in people if m.get("name")}

    # 1. Verify templates directory exists with all 6 Mavo source templates
    tpl_dir = root / "templates"
    assert_true(tpl_dir.is_dir(), "Missing templates/ directory")
    for route in ROUTES:
        assert_true((tpl_dir / route).is_file(), f"Missing Mavo template templates/{route}")

    # 2. Verify WebP thumbnail dimensions and formats
    avatars = list((root / "thumbnails" / "avatars").glob("*.webp"))
    portraits = list((root / "thumbnails" / "portraits").glob("*.webp"))
    cards = list((root / "thumbnails" / "cards").glob("*.webp"))
    assert_true(len(avatars) > 0, "No avatar WebP thumbnails generated")
    assert_true(len(portraits) > 0, "No portrait WebP thumbnails generated")
    assert_true(len(cards) > 0, "No card WebP thumbnails generated")

    for p in avatars:
        with Image.open(p) as im:
            assert_true(im.format == "WEBP", f"{p} is not WEBP")
            assert_true(im.size == (64, 64), f"Avatar {p} expected 64x64, got {im.size}")

    for p in portraits:
        with Image.open(p) as im:
            assert_true(im.format == "WEBP", f"{p} is not WEBP")
            assert_true(im.size == (240, 240), f"Portrait {p} expected 240x240, got {im.size}")

    for p in cards:
        with Image.open(p) as im:
            assert_true(im.format == "WEBP", f"{p} is not WEBP")
            assert_true(im.width <= 400 and im.height > 0, f"Card {p} width > 400: {im.size}")

    # 3. Verify all 6 pre-rendered static HTML files
    for route in ROUTES:
        fpath = root / route
        assert_true(fpath.is_file(), f"Missing pre-rendered {route}")
        raw_html = fpath.read_text(encoding="utf-8")

        # Strip Mavo & TinyMCE from default reader HTML
        assert_true("mavo.es5.min.js" not in raw_html, f"{route} still references mavo.es5.min.js")
        assert_true("mavo.min.css" not in raw_html, f"{route} still references mavo.min.css")
        assert_true("tinymce" not in raw_html.lower(), f"{route} still contains tinymce")

        # Zero unhydrated placeholders
        for bad in (
            'src="null"',
            'href="null"',
            "[website_url]",
            "[authorData.image]",
            "[authorData2.image]",
            "[video_url]",
            "[talk_url]",
            "cdn.jsdelivr.net",
            "raw.githubusercontent.com",
            "plugins.mavo.io",
        ):
            assert_true(bad not in raw_html, f"{route} contains forbidden placeholder/URL: {bad}")

        inspector = DOMInspector()
        inspector.feed(raw_html)

        lazy_count = 0
        for img in inspector.imgs:
            src = img.get("src", "")
            assert_true(bool(src), f"{route} has <img> with empty src")
            assert_true("," not in src, f"{route} has comma-joined img src: {src}")
            if not src.startswith(("http://", "https://", "data:")):
                assert_true((root / src).is_file(), f"{route} references missing local image: {src}")
            if img.get("property") == "image":
                assert_true(src.endswith(".webp"), f"{route} content image not WebP: {src}")
            assert_true(
                bool(img.get("width")) and bool(img.get("height")),
                f"{route} <img> missing explicit width/height: {img}",
            )
            if img.get("loading") == "lazy":
                lazy_count += 1

        assert_true(lazy_count > 0, f"{route} has no lazy-loaded below-the-fold images")

        for lk in inspector.links:
            href = lk.get("href", "")
            assert_true(href != "null", f"{route} has href='null'")
            if href and not href.startswith(("http://", "https://", "mailto:", "#")):
                clean_rel = href.split("?", 1)[0].split("#", 1)[0].lstrip("./")
                if clean_rel:
                    assert_true((root / clean_rel).exists(), f"{route} broken local link: {href}")

        if route == "index.html":
            member_arts = [a for a in inspector.articles if a.get("property") == "member"]
            paper_arts = [a for a in inspector.articles if a.get("property") == "paper"]
            news_spans = [a for t, a in inspector.props if a.get("property") == "news_item"]
            assert_true(
                len(member_arts) == active_people_cnt,
                f"index.html expected {active_people_cnt} active members, got {len(member_arts)}",
            )
            assert_true(len(news_spans) == min(10, len(news)), f"index.html expected 10 news items, got {len(news_spans)}")
            assert_true(len(paper_arts) == min(10, len(pubs)), f"index.html expected 10 papers, got {len(paper_arts)}")

        if route == "pub_details.html":
            pub_arts = [a for a in inspector.articles if a.get("property") == "paper"]
            assert_true(len(pub_arts) == len(pubs), f"pub_details.html expected {len(pubs)} papers, got {len(pub_arts)}")
            assert_true(
                'data-pub-id="policypad-collaborative-prototyping-of-llm-policies"' in raw_html,
                "PolicyPad missing from pub_details.html",
            )
            assert_true(
                "https://www.youtube.com/embed/GbU9EOXjRHQ" in raw_html,
                "PolicyPad normalized YouTube embed missing from pub_details.html",
            )
            for ifr in inspector.iframes:
                assert_true("src" not in ifr, f"pub_details.html iframe should use data-embed-src in static HTML: {ifr}")
                embed = ifr.get("data-embed-src", "")
                assert_true(
                    embed.startswith(("https://www.youtube.com/embed/", "https://player.vimeo.com/video/", "https://video01.")),
                    f"Invalid embed URL in pub_details.html: {embed}",
                )

    print(
        f"[verify] SUCCESS: Verified {len(ROUTES)} routes, "
        f"{len(avatars)} 64x64 avatars, {len(portraits)} 240x240 portraits, {len(cards)} <=400px cards, "
        f"and {len(people_names)} people records."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify pre-rendered Social Futures Lab build.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    verify(args.root.resolve())


if __name__ == "__main__":
    main()
