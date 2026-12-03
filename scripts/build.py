#!/usr/bin/env python3
"""Build-time WebP thumbnail generator and static HTML pre-renderer for Social Futures Lab."""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent.parent
TRANSPARENT_PIXEL = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=="

JOB_TITLES = {
    "pi": "Associate Professor",
    "postdoc": "Postdoctoral Researcher",
    "phd": "PhD Student",
    "visiting": "Visiting Researcher",
    "masters": "Masters Student",
    "undergrad": "Undergraduate Student",
    "intern": "Summer Intern",
}

EDIT_LOADER_SNIPPET = (
    '<script>if(/[?&](edit|login)(?:[=&]|$)/i.test(window.location.search))'
    '{var s=document.createElement("script");s.src="js/edit-loader.js";document.head.appendChild(s);}</script>'
)

LINK_SPECS_PUB = [
    ("pdf_url", "img/pdf.png", "PDF", 25, 25),
    ("website_url", "img/earth4.png", " Website", 21, 21),
    ("code_url", "img/github5.png", " Code", 24, 24),
    ("data_url", "img/data.png", " Data", 21, 21),
    ("slides_url", "img/slides.png", " Slides", 23, 23),
    ("video_url", "img/youtube.jpg", " Video", 23, 23),
    ("talk_url", "img/youtube.jpg", " Talk", 25, 25),
]

LINK_SPECS_THESIS = [
    ("pdf_url", "img/pdf.png", "PDF", 25, 25),
    ("slides_url", "img/slides.png", " Slides", 23, 23),
    ("video_url", "img/youtube.jpg", " Video", 23, 23),
]

LINK_SPECS_MEMBER = [
    ("website_url", "img/earth4.png", " Website", 21, 21),
    ("scholar_url", "img/scholar2.png", "GScholar", 25, 25),
    ("github_url", "img/github5.png", " Github", 24, 24),
    ("twitter_url", "img/twitter4.png", " Twitter", 25, 25),
]

UI_ASSET_SPECS = {
    "img/logo_long.png": ("thumbnails/ui/logo_long.webp", 900),
    "cselogo.png": ("thumbnails/ui/cselogo.webp", 600),
    "img/pdf.png": ("thumbnails/ui/pdf.webp", 64),
    "img/earth4.png": ("thumbnails/ui/earth4.webp", 64),
    "img/github5.png": ("thumbnails/ui/github5.webp", 64),
    "img/data.png": ("thumbnails/ui/data.webp", 64),
    "img/slides.png": ("thumbnails/ui/slides.webp", 64),
    "img/youtube.jpg": ("thumbnails/ui/youtube.webp", 64),
    "img/email2.png": ("thumbnails/ui/email2.webp", 64),
    "img/scholar2.png": ("thumbnails/ui/scholar2.webp", 64),
    "img/twitter4.png": ("thumbnails/ui/twitter4.webp", 64),
    "img/trophy-24.png": ("thumbnails/ui/trophy-24.webp", 48),
}


def esc(val: Any) -> str:
    if val is None:
        return ""
    return html.escape(str(val), quote=True)


def clean_rich_html(raw: Any) -> str:
    """Clean rich HTML authored in TinyMCE without escaping intentional markup."""
    if not raw:
        return ""
    text = str(raw)
    text = re.sub(r"<!--\?xml[^>]*\?-->\s*", "", text)
    text = text.replace('href="sfl-curriculum/"', 'href="https://social.cs.washington.edu/sfl-curriculum/"')
    return text.strip()


def valid_url(val: Any) -> str:
    if not val or not isinstance(val, str):
        return ""
    s = val.strip()
    if not s or s.lower() == "null":
        return ""
    if s == "sfl-curriculum/":
        return "https://social.cs.washington.edu/sfl-curriculum/"
    if not s.startswith(("http://", "https://", "mailto:", "#", "/")) and not (ROOT / s.split("?", 1)[0].split("#", 1)[0]).exists():
        if re.match(r"^[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+(?:/.*)?$", s) and not s.lower().endswith(
            (".html", ".htm", ".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".pdf", ".ico")
        ):
            return f"https://{s}"
    return s


def slugify_filename(source_url: str) -> str:
    parsed = urllib.parse.urlparse(source_url)
    base = urllib.parse.unquote(Path(parsed.path).stem)
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")
    if not slug:
        slug = "img"
    slug = slug[:42].rstrip("-")
    digest = hashlib.sha1(source_url.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}.webp"


class ThumbnailBuilder:
    def __init__(self, repo_root: Path, cache_dir: Path) -> None:
        self.repo_root = repo_root
        self.images_dir = repo_root / "images"
        self.thumbs_dir = repo_root / "thumbnails"
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("avatars", "portraits", "cards", "ui"):
            (self.thumbs_dir / sub).mkdir(parents=True, exist_ok=True)
        self._memo: dict[tuple[str, str], tuple[str, int, int] | None] = {}
        self._build_ui_assets()

    def _build_ui_assets(self) -> None:
        for src_rel, (out_rel, max_w) in UI_ASSET_SPECS.items():
            src_path = self.repo_root / src_rel
            if not src_path.is_file():
                continue
            out_path = self.repo_root / out_rel
            with Image.open(src_path) as im:
                im = ImageOps.exif_transpose(im)
                rgba = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
                w, h = rgba.size
                if w > max_w:
                    nh = max(1, round(h * max_w / w))
                    rgba = rgba.resize((max_w, nh), Image.Resampling.LANCZOS)
                rgba.save(out_path, format="WEBP", quality=85, method=6)

    def _resolve_local_path(self, url: str) -> Path | None:
        # 1. Direct relative path in repo
        direct = self.repo_root / url.lstrip("/")
        if direct.is_file():
            return direct

        # 2. jsDelivr or social.cs.washington.edu /images/<filename>
        m = re.match(r"^https?://cdn\.jsdelivr\.net/gh/[^/]+/[^/]+/images/(.+)$", url)
        if m:
            rel = urllib.parse.unquote(m.group(1))
            candidate = self.images_dir / rel
            if candidate.is_file():
                return candidate

        m2 = re.match(r"^https?://social\.cs\.washington\.edu/images/(.+)$", url)
        if m2:
            rel = urllib.parse.unquote(m2.group(1))
            candidate = self.images_dir / rel
            if candidate.is_file():
                return candidate

        # 3. Basename fallback in images/
        parsed = urllib.parse.urlparse(url)
        basename = urllib.parse.unquote(Path(parsed.path).name)
        if basename:
            candidate = self.images_dir / basename
            if candidate.is_file():
                return candidate

        return None

    def _download_remote(self, url: str) -> bytes | None:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        cached = self.cache_dir / f"{digest}.bin"
        if cached.is_file():
            return cached.read_bytes()
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (compatible; SFLStaticBuilder/1.0)"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status == 200:
                    data = resp.read()
                    cached.write_bytes(data)
                    return data
        except Exception as exc:
            print(f"[build] Warning: remote image unavailable ({url}): {exc}")
        return None

    def _normalize_image(self, im: Image.Image) -> Image.Image:
        im = ImageOps.exif_transpose(im)
        if getattr(im, "is_animated", False):
            im.seek(0)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            return bg
        return im.convert("RGB")

    def _make_fallback_card(self, label: str, out_path: Path) -> tuple[int, int]:
        w, h = 400, 220
        img = Image.new("RGB", (w, h), (248, 250, 252))
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, w - 1, h - 1], outline=(210, 216, 224), width=2)
        logo_path = self.repo_root / "img" / "logo_long.png"
        if logo_path.is_file():
            with Image.open(logo_path) as logo:
                logo_rgba = logo.convert("RGBA")
                target_w = 320
                target_h = max(1, round(logo_rgba.height * target_w / logo_rgba.width))
                logo_resized = logo_rgba.resize((target_w, target_h), Image.Resampling.LANCZOS)
                img.paste(
                    logo_resized,
                    ((w - target_w) // 2, (h - target_h) // 2),
                    mask=logo_resized.split()[3],
                )
        else:
            font = ImageFont.load_default()
            draw.text((24, h // 2 - 8), label[:36], fill=(80, 90, 105), font=font)
        img.save(out_path, format="WEBP", quality=80, method=6)
        return w, h

    def build_thumbnail(self, raw_url: Any, tier: str, fallback_label: str = "Social Futures Lab") -> tuple[str, int, int] | None:
        url = valid_url(raw_url)
        if not url:
            return None

        key = (url, tier)
        if key in self._memo:
            return self._memo[key]

        fname = slugify_filename(url)
        rel_out = f"thumbnails/{tier}/{fname}"
        out_path = self.repo_root / rel_out

        local_src = self._resolve_local_path(url)
        pil_img: Image.Image | None = None

        if local_src is not None:
            try:
                with Image.open(local_src) as opened:
                    pil_img = self._normalize_image(opened)
            except Exception as exc:
                print(f"[build] Warning: failed opening local image {local_src}: {exc}")

        if pil_img is None:
            # If thumbnail already exists on disk (e.g., cached from prior build of external URL), reuse it!
            if out_path.is_file():
                with Image.open(out_path) as existing:
                    res = (rel_out, existing.width, existing.height)
                    self._memo[key] = res
                    return res

            raw_bytes = self._download_remote(url)
            if raw_bytes and not url.lower().endswith(".svg"):
                try:
                    with Image.open(io.BytesIO(raw_bytes)) as opened:
                        pil_img = self._normalize_image(opened)
                except Exception as exc:
                    print(f"[build] Warning: failed decoding downloaded image {url}: {exc}")

        if pil_img is None:
            if tier == "cards":
                w, h = self._make_fallback_card(fallback_label, out_path)
                res = (rel_out, w, h)
                self._memo[key] = res
                return res
            self._memo[key] = None
            return None

        if tier == "avatars":
            out_img = ImageOps.fit(
                pil_img, (64, 64), method=Image.Resampling.LANCZOS, centering=(0.5, 0.38)
            )
            out_img.save(out_path, format="WEBP", quality=76, method=6)
            res = (rel_out, 64, 64)
        elif tier == "portraits":
            out_img = ImageOps.fit(
                pil_img, (240, 240), method=Image.Resampling.LANCZOS, centering=(0.5, 0.35)
            )
            out_img.save(out_path, format="WEBP", quality=74, method=6)
            res = (rel_out, 240, 240)
        elif tier == "cards":
            src_w, src_h = pil_img.size
            target_w = min(400, src_w) if src_w > 0 else 400
            target_h = max(1, round(src_h * target_w / src_w))
            if (target_w, target_h) != (src_w, src_h):
                out_img = pil_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
            else:
                out_img = pil_img
            out_img.save(out_path, format="WEBP", quality=74, method=6)
            res = (rel_out, target_w, target_h)
        else:
            raise ValueError(f"Unknown thumbnail tier: {tier}")

        self._memo[key] = res
        return res


def normalize_embed_url(raw_url: Any) -> str:
    """Convert YouTube, Vimeo, Loom, or Mediasite URLs into valid iframe embed URLs."""
    url = valid_url(raw_url)
    if not url:
        return ""

    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()

    # youtu.be/<id>
    if host in ("youtu.be", "www.youtu.be"):
        vid = parsed.path.strip("/").split("/")[0]
        if vid:
            return f"https://www.youtube.com/embed/{vid}"

    # youtube.com/watch?v=<id> or youtube.com/embed/<id> or youtube.com/shorts/<id>
    if "youtube.com" in host:
        if parsed.path.startswith("/embed/"):
            vid = parsed.path.split("/embed/", 1)[1].split("/")[0]
            if vid:
                return f"https://www.youtube.com/embed/{vid}"
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return f"https://www.youtube.com/embed/{qs['v'][0]}"
        if parsed.path.startswith("/shorts/"):
            vid = parsed.path.split("/shorts/", 1)[1].split("/")[0]
            if vid:
                return f"https://www.youtube.com/embed/{vid}"

    # vimeo.com/<digits> or player.vimeo.com/video/<digits>
    if host == "player.vimeo.com" and parsed.path.startswith("/video/"):
        return url
    if host in ("vimeo.com", "www.vimeo.com"):
        seg = parsed.path.strip("/").split("/")[0]
        if seg.isdigit():
            return f"https://player.vimeo.com/video/{seg}"

    # video01 (Mediasite lecture capture referenced in original pub_details.html mv-if)
    if "video01" in host:
        return url

    return ""


def synthesize_bibtex(paper: dict[str, Any]) -> str:
    existing = (paper.get("bibtex") or "").strip()
    if existing:
        return existing

    pub_id = (paper.get("id") or "paper").strip()
    authors = [
        (a.get("author_name") or "").strip()
        for a in (paper.get("author") or [])
        if (a.get("author_name") or "").strip()
    ]
    author_str = " and ".join(authors)
    title = (paper.get("title") or "").strip()
    year = (paper.get("year") or "").strip()
    venue = (paper.get("conference_full_name") or paper.get("conference") or "").strip()
    links = paper.get("links") or {}
    url = valid_url(links.get("pdf_url")) or valid_url(links.get("website_url"))

    is_journal = "proceedings of the acm" in venue.lower() or "journal" in venue.lower()
    entry_type = "article" if is_journal else "inproceedings"
    venue_field = "journal" if is_journal else "booktitle"

    lines = [f"@{entry_type}{{{pub_id},"]
    if author_str:
        lines.append(f"  author = {{{author_str}}},")
    if title:
        lines.append(f"  title = {{{title}}},")
    if venue:
        lines.append(f"  {venue_field} = {{{venue}}},")
    if year:
        lines.append(f"  year = {{{year}}},")
    if url:
        lines.append(f"  url = {{{url}}}")
    lines.append("}")
    return "\n".join(lines)


def render_authors_html(
    authors: list[dict[str, Any]],
    name_key: str,
    prop_name: str,
    avatar_map: dict[str, str],
    lazy: bool = True,
) -> str:
    parts: list[str] = []
    lazy_attr = ' loading="lazy"' if lazy else ""
    for item in authors or []:
        aname = (item.get(name_key) or "").strip()
        if not aname:
            continue
        avatar_src = avatar_map.get(aname)
        if avatar_src:
            img_html = f'<img src="{esc(avatar_src)}" alt="" width="20" height="20"{lazy_attr}> '
        else:
            img_html = ""
        parts.append(
            f'<span property="{prop_name}">{img_html}<span property="{name_key}">{esc(aname)}</span></span>'
        )
    return "".join(parts)


def render_links_html(
    links: dict[str, Any] | None,
    specs: list[tuple[str, str, str, int, int]],
    lazy: bool = True,
    trailing_breaks: bool = False,
) -> str:
    if not isinstance(links, dict):
        return '<span property="links"></span>'
    lazy_attr = ' loading="lazy"' if lazy else ""
    btns: list[str] = []
    for key, icon, label, w, h in specs:
        href = valid_url(links.get(key))
        if not href:
            continue
        icon_src = UI_ASSET_SPECS.get(icon, (icon, 0))[0]
        btns.append(
            f'<a href="{esc(href)}" property="{key}" class="button">'
            f'<img src="{icon_src}" alt="" width="{w}" height="{h}"{lazy_attr}><span>{esc(label)}</span>'
            f"</a>"
        )
    br_suffix = "<BR><BR>" if trailing_breaks and btns else ""
    return f'<span property="links">{"".join(btns)}{br_suffix}</span>'


def render_top_nav(blog_url: str, include_blog: bool = True) -> str:
    blog_link = f'\n        <a href="{esc(blog_url)}">Blog</a>' if include_blog else ""
    return f"""  <!-- top nav -->
  <div class="container-fluid">
    <div class="row justify-content-md-center">
      <div class="col-xs-12 col-sm-5 col-md-5 col-lg-5">
        <a href="index.html"><img src="thumbnails/ui/logo_long.webp" class="logo" alt="Social Futures Lab" width="900" height="128" style="height: auto;"></a>
      </div>

      <div class="col-md-2 col-lg-2"></div>

      <div class="col-xs-12 col-sm-7 col-md-5 col-lg-5 menu">
        <a href="research.html">Research</a>
        <a href="members.html">Team</a>
        <a href="resources.html">Resources</a>
        <a href="news.html">News</a>{blog_link}
      </div>
    </div>
  </div>"""


def render_footer(extra_scripts: str = "") -> str:
    return f"""  <!-- Footer -->
  <div class="footer"><p>&copy; Social Futures Lab. <a href="https://github.com/Social-Futures-Lab/social-futures-lab.github.io">Site</a> built by <a href="https://homes.cs.washington.edu/~axz/" target="_blank">Amy X. Zhang</a> and <a href="http://jennyfan.com" target="_blank">Jenny Fan</a>.</p>
    <br />
    <a href="https://www.cs.washington.edu/" target="_blank"><img src="thumbnails/ui/cselogo.webp" width="300" height="32" loading="lazy" border="0" alt="UW Paul G. Allen School of Computer Science &amp; Engineering" /></a>
    <br />
  </div>
  <script src="https://ajax.googleapis.com/ajax/libs/jquery/1.11.1/jquery.min.js"></script>
  <script src="js/bootstrap.min.js"></script>{extra_scripts}
  {EDIT_LOADER_SNIPPET}"""


def build_index_html(
    people: list[dict[str, Any]],
    news: list[dict[str, Any]],
    pubs: list[dict[str, Any]],
    courses: list[dict[str, Any]],
    tb: ThumbnailBuilder,
    avatar_map: dict[str, str],
) -> str:
    active_members = [m for m in people if not m.get("alum")]
    member_cards: list[str] = []
    for idx, m in enumerate(active_members):
        name = (m.get("name") or "").strip()
        job_code = (m.get("jobTitle") or "").strip()
        job_label = JOB_TITLES.get(job_code, job_code)
        website_url = valid_url((m.get("links") or {}).get("website_url"))
        portrait = tb.build_thumbnail(m.get("image"), "portraits", fallback_label=name)
        lazy_attr = ' loading="lazy"' if idx >= 8 else ""
        img_tag = ""
        if portrait:
            src, w, h = portrait
            img_tag = f'<img src="{esc(src)}" class="person-img" property="image" alt="" width="{w}" height="{h}"{lazy_attr} style="height: auto;"><br />'
        if website_url:
            name_block = (
                f'<a href="{esc(website_url)}" property="homepage" aria-label="{esc(name)}">'
                f"{img_tag}<span property=\"name\">{esc(name)}</span></a>"
            )
        else:
            name_block = (
                f'<a href="members.html" property="homepage" aria-label="{esc(name)}">'
                f"{img_tag}<span property=\"name\">{esc(name)}</span></a>"
            )
        member_cards.append(
            f"""            <article class="member-index" property="member" typeof="Person">
              <span>
                {name_block}
                <p property="jobTitle">{esc(job_label)}</p>
              </span>
            </article>"""
        )

    news_items_html: list[str] = []
    for item in news[:10]:
        date = (item.get("date") or "").strip()
        title = (item.get("title") or "").strip()
        link_url = valid_url((item.get("link") or {}).get("link_url"))
        arrow_html = ""
        if link_url:
            arrow_html = (
                f' <a href="{esc(link_url)}" class="button">'
                f'<span aria-label="{esc(title)}">&rightarrow;</span></a>'
            )
        news_items_html.append(
            f"""          <span property="news_item">
            <span property="date">{esc(date)}</span>:
            <span property="title">{esc(title)}</span>{arrow_html}
            <br /><br />
          </span>"""
        )

    pub_cards: list[str] = []
    for paper in pubs[:10]:
        title = (paper.get("title") or "").strip()
        pub_id = (paper.get("id") or "").strip()
        card_thumb = tb.build_thumbnail(paper.get("image"), "cards", fallback_label=title)
        thumb_html = ""
        if card_thumb:
            src, w, h = card_thumb
            thumb_html = (
                f'<img class="img-responsive center-block" property="image" '
                f'src="{esc(src)}" alt="{esc(title)}" width="{w}" height="{h}" loading="lazy">'
            )
        authors_html = render_authors_html(
            paper.get("author") or [], "author_name", "author", avatar_map, lazy=True
        )
        conf_url = valid_url(paper.get("conference url"))
        conf = (paper.get("conference") or "").strip()
        year = (paper.get("year") or "").strip()
        if conf_url:
            conf_html = (
                f'<a href="{esc(conf_url)}" property="conference url">'
                f'<span property="conference">{esc(conf)}</span> '
                f'<span property="year">{esc(year)}</span></a>'
            )
        else:
            conf_html = f'<span property="conference">{esc(conf)}</span> <span property="year">{esc(year)}</span>'

        award = (paper.get("award") or "").strip()
        award_html = f' <span class="btn btn-xs btn-warning" property="award">{esc(award)}</span>' if award else ""
        links_html = render_links_html(paper.get("links"), LINK_SPECS_PUB, lazy=True)

        pub_cards.append(
            f"""          <article property="paper">
            <div class="row">
              <div class="col-xs-6 col-sm-3 col-md-3 col-lg-3">
                {thumb_html}
              </div>
              <div class="col-xs-12 col-sm-9 col-md-9 col-lg-9">
                <a href="pub_details.html?id={esc(pub_id)}">
                  <h3 property="title" aria-label="{esc(title)}">{esc(title)}</h3>
                </a>
                <p>{authors_html}</p>
                <p>{conf_html}{award_html}</p>
                {links_html}
              </div>
            </div>
          </article>"""
        )

    course_cards: list[str] = []
    for course in courses:
        title = (course.get("title") or "").strip()
        course_url = valid_url(course.get("course_url"))
        quarter = (course.get("quarter") or "").strip()
        cthumb = tb.build_thumbnail(course.get("image"), "cards", fallback_label=title)
        cthumb_html = ""
        if cthumb:
            src, w, h = cthumb
            cthumb_html = (
                f'<img class="alignleft img-responsive center-block thumbnail" property="image" '
                f'src="{esc(src)}" alt="{esc(title)}" width="{w}" height="{h}" loading="lazy" '
                f'style="width: auto; height: auto;">'
            )
        if course_url:
            title_html = (
                f'<a href="{esc(course_url)}" property="course_url" aria-label="{esc(title)}">'
                f'<h4 property="title" aria-label="{esc(title)}">{esc(title)}</h4></a>'
            )
        else:
            title_html = f'<h4 property="title" aria-label="{esc(title)}">{esc(title)}</h4>'

        course_cards.append(
            f"""            <span property="course_item">
              <div class="row">
                <div class="col-xs-12 col-sm-9 col-md-9 col-lg-9">
                  {cthumb_html}
                </div>
                <div class="col-xs-12 col-sm-9 col-md-9 col-lg-9">
                  {title_html}
                  <p><span property="quarter">{esc(quarter)}</span></p>
                </div>
              </div>
            </span>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <title>Social Futures Lab - UW CSE</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta charset="UTF-8">
  <meta name="description" content="The Social Futures Lab is based out of the Allen School of Computer Science &amp; Engineering at University of Washington. We are reimagining social and collaborative systems to empower people and improve society.">

  <meta property="og:title" content="Social Futures Lab">
  <meta property="og:image" content="cover.jpg">

  <link href="https://fonts.googleapis.com/css2?family=Assistant:wght@400;700&amp;family=Roboto+Mono:ital,wght@0,500;1,300&amp;display=swap" rel="stylesheet">

  <link href="css/bootstrap.min.css" rel="stylesheet">
  <link href="css/style.css" rel="stylesheet">
  <link rel="shortcut icon" href="favicon.ico" type="image/x-icon">
  <link rel="icon" href="favicon.ico" type="image/x-icon">
  <link rel="stylesheet" type="text/css" href="./cursor-chat-v0.2.0/dist/style.css"/>
</head>

<body>
  <!-- cursor chat -->
  <div id="cursor-chat-layer">
    <input type="text" id="cursor-chat-box">
  </div>

  <!-- Skip to content link -->
  <a href="#projects" class="skip-link" style="position: absolute; left: -9999px; opacity: 0;">Skip to main content</a>

{render_top_nav("https://sflblog.substack.com/")}

  <!-- header -->
  <div class="container-fluid">
    <div class="row">
      <div class="col-xs-12 col-sm-12 col-md-12">
        <p class="title">The <b>Social Futures Lab</b> is based out of the <a href="http://cs.uw.edu/">Allen School of Computer Science &amp; Engineering</a> at University of Washington. We are reimagining social and collaborative systems to empower people and improve society. <button type="button" class="btn btn-link" data-toggle="modal" data-target="#modalLong">
          <img src="img/cursor-chat-btn.svg" alt="cursor chat" width="19" height="19"/>
        </button></p>

        <!-- Modal -->
        <div class="modal fade" id="modalLong" tabindex="-1" role="dialog" aria-labelledby="modalLongTitle" aria-hidden="true">
          <div class="modal-dialog" role="document">
            <div class="modal-content">
              <div class="modal-header">
                <h3 class="modal-title" style="font-family: 'Roboto Mono', monospace; color: black">Why do I sometimes see other cursors?</h3>
                <button type="button" class="close" data-dismiss="modal" aria-label="Close">
                  <span aria-hidden="true">&times;</span>
                </button>
              </div>
              <div class="modal-body">
                <p>If you're on desktop, you can chat with other visitors of this site's homepage in real time by pressing <code>/</code>. Other visitors can see your message and respond with their own messages! Press <code>Esc</code> to clear your message.</p>
                <img src="img/cursor-chat.gif" width="960" height="413" loading="lazy" alt="Cursor chat preview" style="width: 100%; height: auto; margin-bottom: 5px"/>
                <p><a href="https://github.com/jackyzha0/cursor-chat">Credits</a></p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <hr />

    <!-- Top section -->
    <div class="row">
      <div class="col-xs-12 col-sm-8 col-md-8 col-lg-8">
        <!-- People -->
        <div id="projects">
          <h2>People</h2>
          <div class="row">
{chr(10).join(member_cards)}
          </div>
        </div>
      </div>

      <div class="col-xs-12 col-sm-1 col-md-1 col-lg-1"></div>

      <div class="col-xs-12 col-sm-4 col-md-4" style="float: right">
        <!-- News -->
        <h2>News</h2>
        <div>
{chr(10).join(news_items_html)}
        </div>
      </div>
    </div>

    <hr />

    <!-- Bottom section -->
    <div class="row">
      <div class="col-xs-12 col-sm-8 col-md-8 col-lg-8">
        <!-- Publications -->
        <div id="papers" class="col-xs-12 col-sm-12 col-md-12 col-lg-12">
          <h2>Latest Publications <a href="research.html" title="All Publications">(see all)</a></h2>
        </div>

        <div>
{chr(10).join(pub_cards)}
        </div>
      </div>

      <div class="col-xs-12 col-sm-1 col-md-1 col-lg-1"></div>

      <div class="col-xs-12 col-sm-4 col-md-4" style="float: right">
        <!-- Courses -->
        <h2>Courses</h2>
        <div class="row">
          <div>
{chr(10).join(course_cards)}
          </div>
        </div>
      </div>
    </div>
  </div>

{render_footer('\n  <script src="./cursor-chat-v0.2.0/dist/cursor-chat.umd.js"></script>')}
</body>
</html>
"""


def build_research_html(
    areas: list[dict[str, Any]],
    pubs: list[dict[str, Any]],
    lbw: list[dict[str, Any]],
    theses: list[dict[str, Any]],
    tb: ThumbnailBuilder,
    avatar_map: dict[str, str],
) -> str:
    area_blocks: list[str] = []
    for idx, area in enumerate(areas):
        title = (area.get("title") or "").strip()
        desc_html = clean_rich_html(area.get("description"))
        proj_parts: list[str] = []
        for proj in area.get("project") or []:
            pname = (proj.get("project_name") or "").strip()
            if not pname:
                continue
            purl = valid_url(proj.get("project_url"))
            if purl:
                inner = f'<a href="{esc(purl)}" property="project_url"><span property="project_name" style="display: inline-block;">{esc(pname)}</span></a>'
            else:
                inner = f'<span property="project_name" style="display: inline-block;">{esc(pname)}</span>'
            proj_parts.append(f'<div property="project" typeof="item" style="display: inline-block;">{inner}</div>')

        authors2_html = render_authors_html(
            area.get("author2") or [], "author_name2", "author2", avatar_map, lazy=(idx >= 3)
        )
        area_blocks.append(
            f"""          <article property="area">
            <div class="col-xs-12 col-sm-4 col-md-4 col-lg-4 research-index">
              <h3 aria-label="{esc(title)}"><span property="title">{esc(title)}</span></h3>
              <p property="description">{desc_html}</p>
              <b>Projects:</b>
              {"".join(proj_parts)}
              <BR>
              {authors2_html}
            </div>
          </article>"""
        )

    pub_blocks: list[str] = []
    for idx, paper in enumerate(pubs):
        lazy = idx >= 2
        lazy_attr = ' loading="lazy"' if lazy else ""
        title = (paper.get("title") or "").strip()
        pub_id = (paper.get("id") or "").strip()
        cthumb = tb.build_thumbnail(paper.get("image"), "cards", fallback_label=title)
        thumb_html = ""
        if cthumb:
            src, w, h = cthumb
            thumb_html = (
                f'<img class="alignleft img-responsive center-block" property="image" '
                f'src="{esc(src)}" alt="{esc(title)}" width="{w}" height="{h}"{lazy_attr} '
                f'style="border: 1px #737373 solid; margin-top: 6px; max-width:100%; width: auto; height: auto;">'
            )
        authors_html = render_authors_html(
            paper.get("author") or [], "author_name", "author", avatar_map, lazy=lazy
        )
        conf_url = valid_url(paper.get("conference url"))
        conf = (paper.get("conference") or "").strip()
        year = (paper.get("year") or "").strip()
        if conf_url:
            conf_html = (
                f'<a href="{esc(conf_url)}" property="conference url">'
                f'<span property="conference">{esc(conf)}</span> '
                f'<span property="year">{esc(year)}</span></a>'
            )
        else:
            conf_html = f'<span property="conference">{esc(conf)}</span> <span property="year">{esc(year)}</span>'

        award = (paper.get("award") or "").strip()
        award_html = ""
        if award:
            award_html = (
                f' <span class="btn btn-xs btn-warning" style="padding-top:2px;">'
                f'<img src="img/trophy-24.png" alt="" width="22" height="22"{lazy_attr} '
                f'style="margin-bottom: 0px;width: 22px; height:22px;"> '
                f'<span property="award">{esc(award)}</span></span>'
            )

        short_abs = clean_rich_html(paper.get("short_abstract"))
        links_html = render_links_html(paper.get("links"), LINK_SPECS_PUB, lazy=True, trailing_breaks=True)

        pub_blocks.append(
            f"""          <article class="row" property="paper">
            <div class="col-xs-8 col-sm-2 col-md-2 col-lg-2">
              {thumb_html}
            </div>
            <div class="col-xs-12 col-sm-10 col-md-10 col-lg-10 pubbody">
              <B>
                <a href="pub_details.html?id={esc(pub_id)}">
                  <span class="mini-header2" property="title">{esc(title)}</span>
                </a>
              </B>
              <BR>
              {authors_html}
              <BR>
              {conf_html}{award_html}
              <BR>
              <div property="short_abstract">{short_abs}</div>
              {links_html}
            </div>
          </article>"""
        )

    lbw_blocks: list[str] = []
    for idx, paper in enumerate(lbw):
        lazy = idx >= 2
        lazy_attr = ' loading="lazy"' if lazy else ""
        title = (paper.get("title") or "").strip()
        cthumb = tb.build_thumbnail(paper.get("image"), "cards", fallback_label=title) if valid_url(paper.get("image")) else None
        thumb_html = ""
        if cthumb:
            src, w, h = cthumb
            thumb_html = (
                f'<img class="alignleft img-responsive center-block" property="image" '
                f'src="{esc(src)}" alt="{esc(title)}" width="{w}" height="{h}"{lazy_attr} '
                f'style="border: 1px #737373 solid; margin-top: 6px; max-width:100%; width: auto; height: auto;">'
            )
        authors_html = render_authors_html(
            paper.get("author") or [], "author_name", "author", avatar_map, lazy=True
        )
        pub_type = (paper.get("publication_type") or "").strip()
        conf_url = valid_url(paper.get("conference url"))
        conf = (paper.get("conference") or "").strip()
        year = (paper.get("year") or "").strip()
        venue_text = " ".join(x for x in (conf, year) if x)
        if conf_url and venue_text:
            conf_html = (
                f' <a href="{esc(conf_url)}" property="conference url">'
                f'<span property="conference">{esc(conf)}</span> '
                f'<span property="year">{esc(year)}</span></a>'
            )
        elif venue_text:
            conf_html = f' <span property="conference">{esc(conf)}</span> <span property="year">{esc(year)}</span>'
        else:
            conf_html = ""

        award = (paper.get("award") or "").strip()
        award_html = ""
        if award:
            award_html = (
                f' <span class="btn btn-xs btn-warning" style="padding-top:2px;">'
                f'<img src="img/trophy-24.png" alt="" width="22" height="22" loading="lazy" '
                f'style="margin-bottom: 0px;width: 22px; height:22px;"> '
                f'<span property="award">{esc(award)}</span></span>'
            )
        links_html = render_links_html(paper.get("links"), LINK_SPECS_PUB, lazy=True, trailing_breaks=True)

        lbw_blocks.append(
            f"""          <article class="row" property="paper">
            <div class="col-xs-8 col-sm-3 col-md-3 col-lg-3">
              {thumb_html}
            </div>
            <div class="col-xs-12 col-sm-9 col-md-9 col-lg-9 pubbody">
              <B><span class="mini-header2" property="title">{esc(title)}</span></B>
              <BR>
              {authors_html}
              <BR>
              <span property="publication_type">{esc(pub_type)}</span>{conf_html}{award_html}
              <BR>
              {links_html}
            </div>
          </article>"""
        )

    thesis_blocks: list[str] = []
    for thesis in theses:
        title = (thesis.get("title") or "").strip()
        authors_html = render_authors_html(
            thesis.get("author") or [], "author_name", "author", avatar_map, lazy=True
        )
        ttype = (thesis.get("type") or "").strip()
        date = (thesis.get("date") or "").strip()
        award = (thesis.get("award") or "").strip()
        award_html = ""
        if award:
            award_html = (
                f' <span class="btn btn-xs btn-warning" style="padding-top:2px;">'
                f'<img src="img/trophy-24.png" alt="" width="22" height="22" loading="lazy" '
                f'style="margin-bottom: 0px;width: 22px; height:22px;"> '
                f'<span property="award">{esc(award)}</span></span>'
            )
        links_html = render_links_html(thesis.get("links"), LINK_SPECS_THESIS, lazy=True, trailing_breaks=True)
        thesis_blocks.append(
            f"""          <article class="row" property="thesis">
            <div class="col-xs-12 col-sm-12 col-md-12 col-lg-12 pubbody">
              <B><span class="mini-header2" property="title">{esc(title)}</span></B><BR>
              {authors_html}
              <BR>
              <span property="type">{esc(ttype)}</span>, <span property="date">{esc(date)}</span>{award_html}
              <BR>
              {links_html}
            </div>
          </article>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <title>Social Futures Lab - UW CSE</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta charset="UTF-8">
  <meta name="description" content="The Social Futures Lab is based out of the Allen School of Computer Science &amp; Engineering at University of Washington. We are reimagining social and collaborative systems to empower people and improve society.">

  <link href="https://fonts.googleapis.com/css2?family=Assistant:wght@400;700&amp;family=Roboto+Mono:ital,wght@0,500;1,300&amp;display=swap" rel="stylesheet">

  <link href="css/bootstrap.min.css" rel="stylesheet">
  <link href="css/style.css" rel="stylesheet">
  <link rel="shortcut icon" href="favicon.ico" type="image/x-icon">
  <link rel="icon" href="favicon.ico" type="image/x-icon">
  <meta property="og:title" content="Social Futures Lab">
  <meta property="og:image" content="cover.jpg">
</head>

<body>
  <!-- Skip to content link -->
  <a href="#main" class="skip-link" style="position: absolute; left: -9999px; opacity: 0;">Skip to main content</a>

{render_top_nav("https://social.cs.washington.edu/sfl-blog/")}

  <div class="container-fluid" id="main">
    <div class="row">
      <div class="col-xs-12 col-sm-12 col-md-12 line">
        <h2>Research Areas</h2>
        <div>
{chr(10).join(area_blocks)}
        </div>
      </div>
    </div>

    <hr />

    <div class="row">
      <div class="col-xs-12 col-sm-8 col-md-8 line">
        <h2>Publications</h2>
        <div>
{chr(10).join(pub_blocks)}
        </div>
      </div>

      <div class="col-xs-12 col-sm-4 col-md-4 line" style="float: right">
        <span class="mini-header"><h2>Late-Breaking Work</h2></span>
        <div>
{chr(10).join(lbw_blocks)}
        </div>

        <span class="mini-header"><h2>Theses</h2></span><BR>
        <div>
{chr(10).join(thesis_blocks)}
        </div>
      </div>
    </div>
  </div>

{render_footer()}
</body>
</html>
"""


def build_members_html(people: list[dict[str, Any]], tb: ThumbnailBuilder) -> str:
    cards: list[str] = []
    emitted_alum_header = False

    for idx, m in enumerate(people):
        is_alum = bool(m.get("alum"))
        name = (m.get("name") or "").strip()
        job_code = (m.get("jobTitle") or "").strip()
        job_label = JOB_TITLES.get(job_code, job_code)
        links = m.get("links") or {}
        website_url = valid_url(links.get("website_url"))
        lazy = idx >= 6
        lazy_attr = ' loading="lazy"' if lazy else ""

        alum_heading = ""
        if (name == "Shagun Jhaver" or is_alum) and not emitted_alum_header:
            emitted_alum_header = True
            alum_heading = '\n            <div class="col-xs-12"><h2>Alumni</h2></div>'

        portrait = tb.build_thumbnail(m.get("image"), "portraits", fallback_label=name)
        img_html = ""
        if portrait:
            src, w, h = portrait
            img_html = f'<img src="{esc(src)}" class="person-img" property="image" alt="" width="{w}" height="{h}"{lazy_attr} style="height: auto;" />'

        if website_url:
            name_html = (
                f'<a href="{esc(website_url)}" property="homepage" aria-label="{esc(name)}">'
                f'<h4><span property="name" aria-label="{esc(name)}">{esc(name)}</span></h4></a>'
            )
        else:
            name_html = f'<h4><span property="name" aria-label="{esc(name)}">{esc(name)}</span></h4>'

        if is_alum:
            outer_cls = "col-xs-6 col-md-2 fix-alum-height"
            thumb_cls = "col-xs-12 col-sm-12 col-md-12 col-lg-12"
            bio_cls = "col-xs-12 col-sm-12 col-md-12 col-lg-12"
            current = (m.get("current") or "").strip()
            details_html = (
                f'<span><span property="current">{esc(current)}</span><BR></span>' if current else ""
            )
        else:
            outer_cls = "col-xs-12 col-md-6 fix-member-height"
            thumb_cls = "col-xs-12 col-sm-12 col-md-4 col-lg-3"
            bio_cls = "col-xs-12 col-sm-12 col-md-8 col-lg-9"
            bio_html = clean_rich_html(m.get("bio"))
            link_btns: list[str] = []
            email = valid_url(links.get("email"))
            if email:
                link_btns.append(
                    f'<a href="mailto:{esc(email)}" class="button">'
                    f'<img src="thumbnails/ui/email2.webp" alt="" width="25" height="25"{lazy_attr}> '
                    f'<span property="email">{esc(email)}</span></a>'
                )
            for key, icon, label, w, h in LINK_SPECS_MEMBER:
                href = valid_url(links.get(key))
                if href:
                    icon_src = UI_ASSET_SPECS.get(icon, (icon, 0))[0]
                    link_btns.append(
                        f'<a href="{esc(href)}" property="{key}" class="button">'
                        f'<img src="{icon_src}" alt="" width="{w}" height="{h}"{lazy_attr}><span>{esc(label)}</span></a>'
                    )
            details_html = (
                f'<span><span property="bio">{bio_html}</span><BR>'
                f'<span property="links">{"".join(link_btns)}</span><BR><BR></span>'
            )

        cards.append(
            f"""          <article class="member-page" property="member" typeof="Person">{alum_heading}
            <div class="{outer_cls}">
              <div class="{thumb_cls}">
                {img_html}
              </div>
              <div class="{bio_cls}">
                {name_html}
                <p property="jobTitle">{esc(job_label)}</p>
                {details_html}
              </div>
            </div>
          </article>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <title>Social Futures Lab - UW CSE</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta charset="UTF-8">
  <meta name="description" content="The Social Futures Lab is based out of the Allen School of Computer Science &amp; Engineering at University of Washington. We are reimagining social and collaborative systems to empower people and improve society.">

  <link href="https://fonts.googleapis.com/css2?family=Assistant:wght@400;700&amp;family=Roboto+Mono:ital,wght@0,500;1,300&amp;display=swap" rel="stylesheet">

  <link href="css/bootstrap.min.css" rel="stylesheet">
  <link href="css/style.css" rel="stylesheet">
  <link rel="shortcut icon" href="favicon.ico" type="image/x-icon">
  <link rel="icon" href="favicon.ico" type="image/x-icon">
  <meta property="og:title" content="Social Futures Lab">
  <meta property="og:image" content="cover.jpg">
</head>

<body>
  <!-- Skip to content link -->
  <a href="#main" class="skip-link" style="position: absolute; left: -9999px; opacity: 0;">Skip to main content</a>

{render_top_nav("https://social.cs.washington.edu/sfl-blog/")}

  <div class="container-fluid" id="main">
    <div class="row">
      <div class="col-xs-12 col-sm-12 col-md-12">
        <h2>Join us!</h2>
        <p>We are excited to hear from motivated and passionate students and researchers who want to join and collaborate with us!</p>
        <br />
        <ul>
          <li><b>Prospective PhD students</b> should <a href="https://www.cs.washington.edu/academics/phd/admissions">apply to the PhD program</a> in the fall. You are welcome to reach out to one of the lab members to learn more about us.</li>
          <li><b>Masters and Undergraduate students</b> should fill out <a href="https://forms.gle/WmkhM7eYA7SC19kV6">this form</a>, which asks you about your research interests, level of commitment, and availability. We review these applications regularly (at least once a quarter), but if there are any projects you are particularly interested in, feel free to reach out to the grad student(s) or postdoc(s) directly at any time.</li>
        </ul>
      </div>
    </div>

    <hr />

    <div class="row">
      <div class="col-xs-12 col-sm-12 col-md-12">
        <h2>Members</h2>
        <div>
          <div class="row">
{chr(10).join(cards)}
          </div>
        </div>
      </div>
    </div>
  </div>

{render_footer()}
</body>
</html>
"""


def build_news_html(news: list[dict[str, Any]], tb: ThumbnailBuilder) -> str:
    items_html: list[str] = []
    for idx, item in enumerate(news):
        lazy_attr = ' loading="lazy"' if idx >= 4 else ""
        title = (item.get("title") or "").strip()
        date = (item.get("date") or "").strip()
        desc_html = clean_rich_html(item.get("description"))
        cthumb = tb.build_thumbnail(item.get("image"), "cards", fallback_label=title)
        thumb_html = ""
        if cthumb:
            src, w, h = cthumb
            thumb_html = (
                f'<img class="alignleft img-responsive center-block thumbnail" property="image" '
                f'src="{esc(src)}" alt="{esc(title)}" width="{w}" height="{h}"{lazy_attr} '
                f'style="width: auto; height: auto;">'
            )
        link = item.get("link") or {}
        link_url = valid_url(link.get("link_url"))
        link_text = (link.get("link_text") or "Link").strip()
        link_block = ""
        if link_url:
            link_block = (
                f'<p><span property="link">'
                f'<a href="{esc(link_url)}" property="link_url">'
                f'<span property="link_text">{esc(link_text)}</span></a></span></p>'
            )

        items_html.append(
            f"""          <span property="news_item">
            <div class="row">
              <div class="col-xs-8 col-sm-3 col-md-3 col-lg-3">
                {thumb_html}
              </div>
              <div class="col-xs-12 col-sm-9 col-md-9 col-lg-9">
                <h4 property="title" aria-label="{esc(title)}">{esc(title)}</h4>
                <p><span property="date">{esc(date)}</span></p>
                <p><span property="description">{desc_html}</span></p>
                {link_block}
              </div>
            </div>
          </span>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <title>Social Futures Lab - UW CSE</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta charset="UTF-8">
  <meta name="description" content="The Social Futures Lab is based out of the Allen School of Computer Science &amp; Engineering at University of Washington. We are reimagining social and collaborative systems to empower people and improve society.">
  <link href="https://fonts.googleapis.com/css2?family=Assistant:wght@400;700&amp;family=Roboto+Mono:ital,wght@0,500;1,300&amp;display=swap" rel="stylesheet">
  <link href="css/bootstrap.min.css" rel="stylesheet">
  <link href="css/style.css" rel="stylesheet">
  <link rel="shortcut icon" href="favicon.ico" type="image/x-icon">
  <link rel="icon" href="favicon.ico" type="image/x-icon">
  <meta property="og:title" content="Social Futures Lab">
  <meta property="og:image" content="cover.jpg">
</head>

<body>
  <!-- Skip to content link -->
  <a href="#main" class="skip-link" style="position: absolute; left: -9999px; opacity: 0;">Skip to main content</a>

{render_top_nav("https://social.cs.washington.edu/sfl-blog/")}

  <!-- main content -->
  <div class="container-fluid" id="main">
    <div class="row">
      <div class="col-xs-12 col-sm-12 col-md-12" id="news">
        <h2>News</h2>
        <div>
{chr(10).join(items_html)}
        </div>
      </div>
    </div>
  </div>

{render_footer()}
</body>
</html>
"""


def build_resources_html(
    courses: list[dict[str, Any]], lectures: list[dict[str, Any]], tb: ThumbnailBuilder
) -> str:
    course_blocks: list[str] = []
    for idx, course in enumerate(courses):
        lazy_attr = ' loading="lazy"' if idx >= 2 else ""
        title = (course.get("title") or "").strip()
        course_url = valid_url(course.get("course_url"))
        quarter = (course.get("quarter") or "").strip()
        desc_html = clean_rich_html(course.get("description"))
        cthumb = tb.build_thumbnail(course.get("image"), "cards", fallback_label=title)
        thumb_html = ""
        if cthumb:
            src, w, h = cthumb
            thumb_html = (
                f'<img class="alignleft img-responsive center-block thumbnail" property="image" '
                f'src="{esc(src)}" alt="{esc(title)}" width="{w}" height="{h}"{lazy_attr} '
                f'style="width: auto; height: auto;">'
            )
        if course_url:
            title_html = (
                f'<a href="{esc(course_url)}" property="course_url" aria-label="{esc(title)}">'
                f'<h4 property="title" aria-label="{esc(title)}">{esc(title)}</h4></a>'
            )
        else:
            title_html = f'<h4 property="title" aria-label="{esc(title)}">{esc(title)}</h4>'

        course_blocks.append(
            f"""          <span property="course_item">
            <div class="row">
              <div class="col-xs-8 col-sm-3 col-md-3 col-lg-3">
                {thumb_html}
              </div>
              <div class="col-xs-12 col-sm-9 col-md-9 col-lg-9">
                {title_html}
                <p><span property="quarter">{esc(quarter)}</span></p>
                <p><span property="description">{desc_html}</span></p>
              </div>
            </div>
          </span>"""
        )

    lecture_blocks: list[str] = []
    for lec in lectures:
        title = (lec.get("title") or "").strip()
        module_url = valid_url(lec.get("module_url"))
        taught_when = clean_rich_html(lec.get("taught_when"))
        desc_html = clean_rich_html(lec.get("description"))
        cthumb = tb.build_thumbnail(lec.get("image"), "cards", fallback_label=title)
        thumb_html = ""
        if cthumb:
            src, w, h = cthumb
            thumb_html = (
                f'<img class="alignleft img-responsive center-block thumbnail" property="image" '
                f'src="{esc(src)}" alt="{esc(title)}" width="{w}" height="{h}" loading="lazy" '
                f'style="width: auto; height: auto;">'
            )
        if module_url:
            title_html = (
                f'<a href="{esc(module_url)}" property="module_url" aria-label="{esc(title)}">'
                f'<h4 property="title" aria-label="{esc(title)}">{esc(title)}</h4></a>'
            )
        else:
            title_html = f'<h4 property="title" aria-label="{esc(title)}">{esc(title)}</h4>'

        lecture_blocks.append(
            f"""          <span property="lecture_item">
            <div class="row">
              <div class="col-xs-8 col-sm-3 col-md-3 col-lg-3">
                {thumb_html}
              </div>
              <div class="col-xs-12 col-sm-9 col-md-9 col-lg-9">
                {title_html}
                <p><span property="taught_when">{taught_when}</span></p>
                <p><span property="description">{desc_html}</span></p>
              </div>
            </div>
          </span>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <title>Social Futures Lab - UW CSE</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta charset="UTF-8">
  <meta name="description" content="The Social Futures Lab is based out of the Allen School of Computer Science &amp; Engineering at University of Washington. We are reimagining social and collaborative systems to empower people and improve society.">

  <link href="https://fonts.googleapis.com/css2?family=Assistant:wght@400;700&amp;family=Roboto+Mono:ital,wght@0,500;1,300&amp;display=swap" rel="stylesheet">

  <link href="css/bootstrap.min.css" rel="stylesheet">
  <link href="css/style.css" rel="stylesheet">
  <link rel="shortcut icon" href="favicon.ico" type="image/x-icon">
  <link rel="icon" href="favicon.ico" type="image/x-icon">
  <meta property="og:title" content="Social Futures Lab">
  <meta property="og:image" content="cover.jpg">
</head>

<body>
  <!-- Skip to content link -->
  <a href="#main" class="skip-link" style="position: absolute; left: -9999px; opacity: 0;">Skip to main content</a>

{render_top_nav("https://social.cs.washington.edu/sfl-blog/")}

  <!-- main content -->
  <div class="container-fluid" id="main">
    <div class="row">
      <div class="col-xs-12 col-sm-12 col-md-12">
        <h2>Courses</h2>
        <div>
{chr(10).join(course_blocks)}
        </div>
      </div>
    </div>

    <div class="row">
      <div class="col-xs-12 col-sm-12 col-md-12">
        <h2>Lecture Modules</h2>
        <div>
{chr(10).join(lecture_blocks)}
        </div>
      </div>
    </div>
  </div>

{render_footer()}
</body>
</html>
"""


def build_pub_details_html(
    pubs: list[dict[str, Any]], tb: ThumbnailBuilder, avatar_map: dict[str, str]
) -> str:
    articles: list[str] = []
    for paper in pubs:
        pub_id = (paper.get("id") or "").strip()
        title = (paper.get("title") or "").strip()
        links = paper.get("links") or {}
        cthumb = tb.build_thumbnail(paper.get("image"), "cards", fallback_label=title)
        thumb_html = ""
        if cthumb:
            src, w, h = cthumb
            thumb_html = (
                f'<img class="img-responsive center-block" property="image" '
                f'src="{esc(src)}" alt="{esc(title)}" width="{w}" height="{h}" loading="lazy" '
                f'style="border: 1px #737373 solid; margin-top: 6px; max-width:100%">'
            )

        video_embed = normalize_embed_url(links.get("video_url") or paper.get("video_url"))
        talk_embed = normalize_embed_url(links.get("talk_url") or paper.get("talk_url"))
        embeds_html: list[str] = []
        if video_embed:
            embeds_html.append(
                f'<BR><iframe style="max-width: 100%;" width="375" height="225" '
                f'data-embed-src="{esc(video_embed)}" title="{esc(title)} video" '
                f'frameborder="0" allow="accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture" '
                f"allowfullscreen></iframe>"
            )
        if talk_embed:
            embeds_html.append(
                f'<BR><BR><iframe style="max-width: 100%;" width="375" height="225" '
                f'data-embed-src="{esc(talk_embed)}" title="{esc(title)} talk" '
                f'frameborder="0" allow="accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture" '
                f"allowfullscreen></iframe>"
            )

        authors_html = render_authors_html(
            paper.get("author") or [], "author_name", "author", avatar_map, lazy=True
        )
        conf_full = (paper.get("conference_full_name") or "").strip()
        conf_full_html = (
            f'<i><span style="color: gray;" property="conference_full_name">{esc(conf_full)}</span></i><BR>'
            if conf_full
            else ""
        )
        conf_url = valid_url(paper.get("conference url"))
        conf = (paper.get("conference") or "").strip()
        year = (paper.get("year") or "").strip()
        if conf_url:
            conf_html = (
                f'<a href="{esc(conf_url)}" property="conference url">'
                f'<span property="conference">{esc(conf)}</span> '
                f'<span property="year">{esc(year)}</span></a>'
            )
        else:
            conf_html = f'<span property="conference">{esc(conf)}</span> <span property="year">{esc(year)}</span>'

        award = (paper.get("award") or "").strip()
        award_html = ""
        if award:
            award_html = (
                f' <span class="btn btn-xs btn-warning" style="padding-top:2px;">'
                f'<img src="img/trophy-24.png" alt="" width="22" height="22" loading="lazy" '
                f'style="margin-bottom: 0px;width: 22px; height:22px;"> '
                f'<span property="award">{esc(award)}</span></span>'
            )

        links_html = render_links_html(links, LINK_SPECS_PUB, lazy=True)
        abstract_html = clean_rich_html(paper.get("abstract"))
        bibtex_text = synthesize_bibtex(paper)

        articles.append(
            f"""          <article class="row pub-detail-item" property="paper" id="{esc(pub_id)}" data-pub-id="{esc(pub_id)}">
            <div class="col-xs-8 col-sm-3 col-md-3 col-lg-3">
              {thumb_html}
              {"".join(embeds_html)}
              <BR><BR>
            </div>
            <div class="col-xs-12 col-sm-8 col-md-8 col-lg-8 pubbody" style="margin-left: 10px;">
              <B><span class="mini-header2" property="title">{esc(title)}</span></B><BR>
              {authors_html}
              <BR>
              {conf_full_html}
              {conf_html}{award_html}
              <BR>
              {links_html}
              <BR>
              <B>Abstract:</B><BR>
              <span property="abstract">{abstract_html}</span>
              <BR><BR>
              <B>Bibtex:</B><BR>
              <div style="font-family: Courier; white-space: pre-wrap;" property="bibtex">{esc(bibtex_text)}</div>
            </div>
          </article>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <title>Social Futures Lab - UW CSE</title>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta charset="UTF-8">
  <meta name="description" content="The Social Futures Lab is based out of the Allen School of Computer Science &amp; Engineering at University of Washington. We are reimagining social and collaborative systems to empower people and improve society.">

  <link href="https://fonts.googleapis.com/css2?family=Assistant:wght@400;700&amp;family=Roboto+Mono:ital,wght@0,500;1,300&amp;display=swap" rel="stylesheet">

  <link href="css/bootstrap.min.css" rel="stylesheet">
  <link href="css/style.css" rel="stylesheet">
  <link rel="shortcut icon" href="favicon.ico" type="image/x-icon">
  <link rel="icon" href="favicon.ico" type="image/x-icon">
  <meta property="og:title" content="Social Futures Lab">
  <meta property="og:image" content="cover.jpg">
  <style>html.js-pub-filter .pub-detail-item {{ display: none; }}</style>
  <script>
  (function() {{
    var sp = new URLSearchParams(window.location.search);
    if (sp.get("id") && !sp.has("edit") && !sp.has("login")) {{
      document.documentElement.classList.add("js-pub-filter");
    }}
  }})();
  </script>
</head>

<body>
{render_top_nav("", include_blog=False)}

  <div class="container-fluid">
    <div class="row">
      <div class="col-xs-12 col-sm-12 col-md-12 line">
        <div id="pub-details-root">
{chr(10).join(articles)}
        </div>
        <script>
        (function() {{
          var sp = new URLSearchParams(window.location.search);
          if (sp.has("edit") || sp.has("login")) return;
          var id = sp.get("id");
          var root = document.getElementById("pub-details-root");
          if (!root) return;
          var items = root.querySelectorAll(".pub-detail-item");
          var target = null;
          if (id) {{
            for (var k = 0; k < items.length; k++) {{
              if (items[k].getAttribute("data-pub-id") === id) {{
                target = items[k];
                break;
              }}
            }}
          }} else if (items.length > 0) {{
            target = items[0];
          }}
          if (id && target) {{
            for (var i = 0; i < items.length; i++) {{
              if (items[i] !== target) items[i].remove();
            }}
          }}
          if (target) {{
            var hero = target.querySelector('img[property="image"]');
            if (hero) hero.removeAttribute("loading");
            var avatars = target.querySelectorAll('[property="author"] img, [property="links"] img');
            for (var a = 0; a < avatars.length; a++) avatars[a].removeAttribute("loading");
            var iframes = target.querySelectorAll("iframe[data-embed-src]");
            for (var j = 0; j < iframes.length; j++) {{
              iframes[j].setAttribute("src", iframes[j].getAttribute("data-embed-src"));
            }}
          }}
          document.documentElement.classList.remove("js-pub-filter");
        }})();
        </script>
      </div>
    </div>
  </div>

{render_footer()}
</body>
</html>
"""


def sanitize_templates(templates_dir: Path) -> None:
    """Ensure Mavo templates in templates/ do not fire 404s for unhydrated src='null' / [var] placeholders."""
    people_hidden_block = """        <div mv-bar="none" mv-app="people" mv-source="https://github.com/Social-Futures-Lab/social-futures-lab.github.io" style="display:none;">
          <article class="member-index" property="member" typeof="Person" mv-multiple>
            <img src="data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==" class="person-img" property="image" alt="" />
            <span property="name">Name</span>
            <meta property="id" content="[name]">
          </article>
          <div hidden>
            <datalist id="memberList">
              <option property="person" mv-multiple mv-value="name"></option>
            </datalist>
          </div>
        </div>
"""
    for tpl_path in sorted(templates_dir.glob("*.html")):
        content = tpl_path.read_text(encoding="utf-8")
        # Strip static mavo CSS/JS from <head> since js/edit-loader.js injects them dynamically
        content = re.sub(r'\s*<link[^>]*href=["\']css/mavo\.min\.css["\'][^>]*>', "", content)
        content = re.sub(r'\s*<script[^>]*src=["\']js/mavo\.es5\.min\.js["\'][^>]*></script>', "", content)
        # Replace broken src="null" on <img ...> with 1x1 transparent GIF data URI
        content = content.replace('src="null"', f'src="{TRANSPARENT_PIXEL}"')
        # Replace bracketed image/iframe src attributes with mv-attr-src so browser never requests literal [%5B...%5D]
        content = content.replace('src="[authorData.image]"', 'mv-attr-src="[authorData.image]"')
        content = content.replace('src="[authorData2.image]"', 'mv-attr-src="[authorData2.image]"')
        content = content.replace('src="[video_url]"', 'mv-attr-src="[video_url]"')
        content = content.replace('src="[talk_url]"', 'mv-attr-src="[talk_url]"')

        if tpl_path.name == "pub_details.html" and 'mv-app="people"' not in content:
            content = content.replace(
                '<div class="col-xs-12 col-sm-12 col-md-12 line">',
                '<div class="col-xs-12 col-sm-12 col-md-12 line">\n' + people_hidden_block,
                1,
            )

        tpl_path.write_text(content, encoding="utf-8")


def stage_site_dir(repo_root: Path, site_dir: Path) -> None:
    if site_dir.exists():
        shutil.rmtree(site_dir)
    site_dir.mkdir(parents=True, exist_ok=True)

    skip_names = {
        ".git",
        ".github",
        "__pycache__",
        ".pytest_cache",
        site_dir.name,
    }
    for entry in repo_root.iterdir():
        if entry.name in skip_names:
            continue
        dest = site_dir / entry.name
        if entry.is_dir():
            shutil.copytree(entry, dest)
        else:
            shutil.copy2(entry, dest)
    (site_dir / ".nojekyll").write_text("", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Pre-render static HTML and WebP thumbnails.")
    parser.add_argument(
        "--site-dir",
        type=Path,
        default=None,
        help="Optional directory to stage complete deployable GitHub Pages artifact (e.g., _site).",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path("/tmp/sfl_img_cache"),
        help="Directory for caching downloaded external images.",
    )
    args = parser.parse_args()

    templates_dir = ROOT / "templates"
    if templates_dir.is_dir():
        sanitize_templates(templates_dir)

    people = json.loads((ROOT / "people.json").read_text(encoding="utf-8"))["member"]
    pubs = json.loads((ROOT / "publications.json").read_text(encoding="utf-8"))["paper"]
    news = json.loads((ROOT / "news.json").read_text(encoding="utf-8"))["news_item"]
    courses = json.loads((ROOT / "courses.json").read_text(encoding="utf-8"))["course_item"]
    areas = json.loads((ROOT / "research_areas.json").read_text(encoding="utf-8"))["area"]
    lbw = json.loads((ROOT / "latebreakingwork.json").read_text(encoding="utf-8"))["paper"]
    theses = json.loads((ROOT / "theses.json").read_text(encoding="utf-8"))["thesis"]
    lectures = json.loads((ROOT / "lectures.json").read_text(encoding="utf-8"))["lecture_item"]

    tb = ThumbnailBuilder(ROOT, args.cache_dir)

    # Pre-build exact-match author avatar lookup from people.json
    avatar_map: dict[str, str] = {}
    for m in people:
        name = (m.get("name") or "").strip()
        if not name:
            continue
        av = tb.build_thumbnail(m.get("image"), "avatars", fallback_label=name)
        if av:
            avatar_map[name] = av[0]

    outputs = {
        "index.html": build_index_html(people, news, pubs, courses, tb, avatar_map),
        "research.html": build_research_html(areas, pubs, lbw, theses, tb, avatar_map),
        "members.html": build_members_html(people, tb),
        "news.html": build_news_html(news, tb),
        "resources.html": build_resources_html(courses, lectures, tb),
        "pub_details.html": build_pub_details_html(pubs, tb, avatar_map),
    }

    for filename, html_text in outputs.items():
        (ROOT / filename).write_text(html_text, encoding="utf-8")
        print(f"[build] Wrote {filename} ({len(html_text):,} bytes)")

    avatar_cnt = len(list((ROOT / "thumbnails" / "avatars").glob("*.webp")))
    portrait_cnt = len(list((ROOT / "thumbnails" / "portraits").glob("*.webp")))
    card_cnt = len(list((ROOT / "thumbnails" / "cards").glob("*.webp")))
    print(f"[build] WebP thumbnails ready: {avatar_cnt} avatars, {portrait_cnt} portraits, {card_cnt} cards")

    if args.site_dir is not None:
        site_path = args.site_dir if args.site_dir.is_absolute() else (ROOT / args.site_dir)
        stage_site_dir(ROOT, site_path)
        print(f"[build] Staged GitHub Pages artifact in {site_path}")


if __name__ == "__main__":
    main()
