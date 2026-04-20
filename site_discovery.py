"""
从任意站内 URL 推断主站，并尝试发现最新文章链接（优先 RSS/Atom，其次首页 HTML 链接启发式）。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from urllib.parse import urlparse, urljoin, urlunparse

import requests
from bs4 import BeautifulSoup

from scraper import HEADERS

FETCH_TIMEOUT = 18


def fetch_text(url: str) -> str | None:
    try:
        r = requests.get(url, headers=HEADERS, timeout=FETCH_TIMEOUT)
        r.raise_for_status()
        r.encoding = r.apparent_encoding or getattr(r, "encoding", None) or "utf-8"
        return r.text
    except Exception:
        return None


def origin_url(url: str) -> str:
    p = urlparse(url.strip())
    return urlunparse((p.scheme, p.netloc, "/", "", "", ""))


def normalize_href(href: str, base: str) -> str | None:
    if not href or href.startswith("#") or href.lower().startswith("javascript:"):
        return None
    joined = urljoin(base, href)
    p = urlparse(joined)
    if p.scheme not in ("http", "https"):
        return None
    return urlunparse((p.scheme, p.netloc, p.path, p.params, p.query, ""))


_STATIC = re.compile(r"\.(jpg|jpeg|png|gif|webp|svg|css|js|ico|pdf|zip|rss|xml)$", re.I)
_EXCLUDE = re.compile(
    r"/tag/|/tags/|/category/|/author/|/search|/login|/register|/cart|/wp-admin|/wp-json|"
    r"/feed/?$|/rss/?$|/oauth|/api/",
    re.I,
)


def _local_tag(el) -> str:
    if not el.tag:
        return ""
    return el.tag.split("}")[-1]


def is_candidate_article(url: str, site_netloc: str) -> bool:
    p = urlparse(url)
    if p.netloc != site_netloc:
        return False
    path = p.path or ""
    if _STATIC.search(path.split("?")[0]):
        return False
    if _EXCLUDE.search(path):
        return False
    if p.query and re.search(r"(^|&)(p|attachment_id|id|article)=\d+", p.query, re.I):
        return True
    if not path or path == "/":
        return False
    if re.search(r"/20\d{2}/", path):
        return True
    if re.search(r"/(article|news|post|story|content|detail|item|archives)/", path, re.I):
        return True
    segments = [s for s in path.split("/") if s]
    if len(segments) >= 3:
        return True
    if len(segments) == 2 and len(segments[-1]) > 12:
        return True
    if len(segments) == 1 and len(segments[0]) > 20:
        return True
    return False


def extract_feed_links_from_html(html: str, base: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    feeds: list[str] = []
    for link in soup.find_all("link"):
        rel = link.get("rel")
        if rel is None:
            continue
        rel_s = " ".join(rel) if isinstance(rel, list) else str(rel)
        rel_s = rel_s.lower()
        typ = (link.get("type") or "").lower()
        if "alternate" not in rel_s:
            continue
        if not any(x in typ for x in ("rss", "atom", "xml")) and "xml" not in typ:
            continue
        href = link.get("href")
        if href:
            u = normalize_href(href, base)
            if u:
                feeds.append(u)
    return feeds


def parse_feed_xml(xml_text: str) -> list[str]:
    urls: list[str] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return urls

    for elem in root.iter():
        if _local_tag(elem) != "item":
            continue
        for child in elem:
            if _local_tag(child) == "link" and (child.text or "").strip():
                urls.append(child.text.strip())
                break
    if urls:
        return urls

    for elem in root.iter():
        if _local_tag(elem) != "entry":
            continue
        href = None
        for child in elem:
            if _local_tag(child) != "link":
                continue
            rel = (child.get("rel") or "alternate").lower()
            h = child.get("href")
            if h and rel in ("alternate", "self", ""):
                href = h
                break
        if href:
            urls.append(href)
    return urls


def _feed_urls_from_homepage(origin: str) -> list[str]:
    base = origin.rstrip("/") + "/"
    html = fetch_text(base)
    if not html:
        return []
    found = extract_feed_links_from_html(html, base)
    common = ["/feed", "/feed/", "/rss", "/rss.xml", "/feed.xml", "/atom.xml", "/news/feed/", "/?feed=rss2"]
    for path in common:
        found.append(urljoin(base, path.lstrip("/")))
    return list(dict.fromkeys(found))


def try_discover_feed(origin: str) -> tuple[list[str], str | None]:
    """尝试抓取 RSS/Atom，返回 (文章链接列表, 实际可用的 feed URL)。"""
    candidates = _feed_urls_from_homepage(origin)
    seen: set[str] = set()
    for feed_url in candidates:
        if not feed_url or feed_url in seen:
            continue
        seen.add(feed_url)
        xml_text = fetch_text(feed_url)
        if not xml_text or "<" not in xml_text[:200]:
            continue
        head = xml_text[:800].lower()
        if not any(x in head for x in ("<rss", "<feed", "<rdf", "channel")):
            continue
        links = parse_feed_xml(xml_text)
        if links:
            return links, feed_url
    return [], None


def links_from_listing_html(html: str, page_url: str, site_netloc: str, limit: int = 60) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    out: list[str] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        u = normalize_href(a["href"], page_url)
        if not u or u in seen:
            continue
        if not is_candidate_article(u, site_netloc):
            continue
        seen.add(u)
        out.append(u)
        if len(out) >= limit:
            break
    return out


def discover_latest_urls(seed_url: str, max_count: int = 5) -> dict:
    """
    返回:
      base: 主站根 URL
      discovered: 最多 max_count 条文章 URL
      source: 'rss' | 'html'
      feed_url: 若来自订阅则为 feed 地址
    """
    seed_url = seed_url.strip()
    p = urlparse(seed_url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ValueError("请提供有效的 http(s) 链接")

    origin = origin_url(seed_url)
    site_netloc = p.netloc

    feed_items, feed_used = try_discover_feed(origin)
    picked: list[str] = []
    seen: set[str] = set()
    if feed_items:
        for u in feed_items:
            u = u.strip()
            if not u or u in seen:
                continue
            pu = urlparse(u)
            if pu.netloc != site_netloc:
                continue
            seen.add(u)
            if is_candidate_article(u, site_netloc) or _rss_item_relaxed(u):
                picked.append(u)
            if len(picked) >= max_count * 2:
                break
        if picked:
            return {
                "base": origin,
                "discovered": picked[:max_count],
                "source": "rss",
                "feed_url": feed_used,
            }

    pages = [origin.rstrip("/") + "/"]
    if seed_url.rstrip("/") != pages[0].rstrip("/"):
        pages.append(seed_url)

    collected: list[str] = []
    seen.clear()
    for page in pages:
        html = fetch_text(page)
        if not html:
            continue
        for u in links_from_listing_html(html, page, site_netloc, limit=80):
            if u not in seen:
                seen.add(u)
                collected.append(u)
            if len(collected) >= max_count * 3:
                break
        if len(collected) >= max_count:
            break

    return {
        "base": origin,
        "discovered": collected[:max_count],
        "source": "html",
        "feed_url": None,
    }


def _rss_item_relaxed(url: str) -> bool:
    """RSS 里偶发短链接 / 带查询参数的文章页。"""
    p = urlparse(url)
    path = p.path or ""
    if _STATIC.search(path):
        return False
    if p.query and re.search(r"(^|&)(p|story_fbid|id)=\d+", p.query, re.I):
        return True
    return len(path) > 1 and path not in ("/feed", "/rss")

