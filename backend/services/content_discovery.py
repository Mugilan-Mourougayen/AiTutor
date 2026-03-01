import html
import os
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any, Dict, List, Tuple
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

try:
    import feedparser
except Exception:
    feedparser = None

try:
    import trafilatura
except Exception:
    trafilatura = None

ALLOWED_SCRAPE_DOMAINS = {
    "example.com",
    "www.example.com",
    "wikipedia.org",
    "www.wikipedia.org",
    "docs.python.org",
    "dev.to",
    "www.freecodecamp.org",
    "freecodecamp.org",
    "medium.com",
    "www.medium.com",
}

DEFAULT_RSS_FEEDS = [
    "https://dev.to/feed",
    "https://www.freecodecamp.org/news/rss/",
    "https://hnrss.org/frontpage",
]

STOPWORDS = {
    "the", "is", "a", "an", "to", "of", "and", "in", "for", "on", "with", "about",
    "please", "can", "you", "me", "i", "we", "it", "this", "that", "at", "by", "from",
}

_rss_feed_cache: Dict[str, Dict[str, Any]] = {}
_recommendation_scrape_cache: Dict[str, bool] = {}


def _csv_env_list(name: str) -> List[str]:
    raw = os.getenv(name, "")
    vals = [v.strip() for v in raw.split(",") if v.strip()]
    return list(dict.fromkeys(vals))


def ascii_fold(text: str) -> str:
    if not text:
        return ""
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def tokenize(text: str) -> List[str]:
    clean = re.sub(r"[^a-zA-Z0-9\s]", " ", ascii_fold(text).lower())
    return [tok for tok in clean.split() if tok and tok not in STOPWORDS]


def overlap_score(a: str, b: str) -> int:
    ta = set(tokenize(a))
    tb = set(tokenize(b))
    return len(ta.intersection(tb))


def build_recommendation_query(topic: str, history: List[Dict[str, Any]]) -> str:
    user_msgs = [str(m.get("content") or "") for m in history if m.get("role") == "user"][-6:]
    assistant_msgs = [str(m.get("content") or "") for m in history if m.get("role") == "assistant"][-4:]
    merged = " ".join(user_msgs + assistant_msgs)
    tokens = [t for t in tokenize(merged) if len(t) >= 3]
    counts = Counter(tokens)
    banned = {"topic", "explain", "summary", "question", "answer", "learn", "learning", "video"}
    filtered = [tok for tok, _freq in counts.most_common(8) if tok not in banned]
    if not filtered:
        return topic
    return f"{topic} {' '.join(filtered[:4])}".strip()


def enrich_recommendation_query(query: str, source_hint: str) -> str:
    base = (query or "").strip()
    hint = (source_hint or "").strip()
    if not hint:
        return base
    base_tokens = set(tokenize(base))
    hint_tokens = [t for t in tokenize(hint) if len(t) >= 3]
    to_add = [t for t in hint_tokens if t not in base_tokens][:4]
    if not to_add:
        return base
    return f"{base} {' '.join(to_add)}".strip()


def topic_anchor_tokens(topic: str) -> List[str]:
    generic = {
        "topic",
        "learning",
        "learn",
        "study",
        "basics",
        "basic",
        "beginner",
        "beginners",
        "introduction",
        "intro",
        "guide",
        "course",
    }
    anchors = [t for t in tokenize(topic) if len(t) >= 3 and t not in generic]
    if anchors:
        return list(dict.fromkeys(anchors))
    fallback = [t for t in tokenize(topic) if len(t) >= 2]
    return list(dict.fromkeys(fallback))


def is_post_topic_aligned(topic: str, title: str, snippet: str, url: str) -> bool:
    anchors = topic_anchor_tokens(topic)
    if not anchors:
        return True

    text_tokens = set(tokenize(f"{title} {snippet}"))
    path_tokens = set(tokenize((urlparse(url).path or "").replace("/", " ")))
    all_tokens = text_tokens.union(path_tokens)
    matched = [a for a in anchors if a in all_tokens]
    topic_overlap = overlap_score(f"{title} {snippet}", topic)

    if not matched and topic_overlap <= 0:
        return False

    if len(anchors) <= 2:
        return len(matched) >= 1 or topic_overlap >= 1
    return len(matched) >= 2 or (len(matched) / len(anchors) >= 0.4) or topic_overlap >= 2


def browser_like_headers() -> Dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }


def get_blog_rss_feeds() -> List[str]:
    return _csv_env_list("BLOG_RSS_FEEDS") or DEFAULT_RSS_FEEDS[:]


def is_first_party_feed_link(feed_url: str, post_url: str) -> bool:
    try:
        feed_domain = (urlparse(feed_url).netloc or "").lower().lstrip(".")
        post_domain = (urlparse(post_url).netloc or "").lower().lstrip(".")
        if not feed_domain or not post_domain:
            return False
        if feed_domain == post_domain:
            return True
        feed_base = feed_domain[4:] if feed_domain.startswith("www.") else feed_domain
        post_base = post_domain[4:] if post_domain.startswith("www.") else post_domain
        return feed_base == post_base
    except Exception:
        return False


def clean_feed_text(value: Any, max_len: int = 280) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    cleaned = BeautifulSoup(html.unescape(raw), "html.parser").get_text(" ", strip=True)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len].rstrip() + "..."


def list_posts_from_rss_et(feed_url: str, limit_per_feed: int) -> List[Dict[str, str]]:
    try:
        resp = requests.get(feed_url, headers=browser_like_headers(), timeout=12)
        if not resp.ok:
            return []
        root = ET.fromstring(resp.text)
    except Exception:
        return []

    source = feed_url
    channel = root.find("channel")
    if channel is None:
        channel = root.find("./{*}channel")
    if channel is not None:
        source = (channel.findtext("title") or channel.findtext("{*}title") or feed_url).strip()
    else:
        source = (root.findtext("./{*}title") or feed_url).strip()

    entries = []
    items = root.findall(".//item")
    if not items:
        items = root.findall(".//{*}entry")
    for item in items[: max(1, int(limit_per_feed or 1))]:
        title = (item.findtext("title") or item.findtext("{*}title") or "Untitled").strip()
        link = (item.findtext("link") or item.findtext("{*}link") or "").strip()
        if not link:
            link_el = item.find("link") or item.find("{*}link")
            if link_el is not None:
                link = (link_el.attrib.get("href") or (link_el.text or "")).strip()
        summary = (
            item.findtext("description")
            or item.findtext("{*}description")
            or item.findtext("summary")
            or item.findtext("{*}summary")
            or ""
        )
        if not link.startswith("http"):
            continue
        entries.append(
            {
                "title": title or "Untitled",
                "url": link,
                "source": source or feed_url,
                "feed_url": feed_url,
                "snippet": clean_feed_text(summary),
            }
        )
    return entries


def list_posts_from_rss(feeds: List[str], limit_per_feed: int = 6) -> List[Dict[str, str]]:
    results: List[Dict[str, str]] = []
    seen_urls = set()
    now_ts = time.time()
    cache_ttl_sec = 900

    for feed_url in feeds:
        if not feed_url:
            continue
        cached = _rss_feed_cache.get(feed_url)
        feed_entries: List[Dict[str, str]] = []
        if cached and (now_ts - float(cached.get("ts", 0))) < cache_ttl_sec:
            feed_entries = list(cached.get("entries") or [])
        else:
            parsed_entries: List[Dict[str, str]] = []
            if feedparser is not None:
                try:
                    parsed = feedparser.parse(feed_url)
                    source = str(getattr(getattr(parsed, "feed", {}), "title", "") or feed_url).strip()
                    for entry in list(getattr(parsed, "entries", []) or [])[: max(1, int(limit_per_feed or 1))]:
                        title = str(getattr(entry, "title", "") or "Untitled").strip()
                        url = str(getattr(entry, "link", "") or "").strip()
                        snippet = clean_feed_text(
                            getattr(entry, "summary", "")
                            or getattr(entry, "description", "")
                        )
                        if not url.startswith("http"):
                            continue
                        parsed_entries.append(
                            {
                                "title": title or "Untitled",
                                "url": url,
                                "source": source or feed_url,
                                "feed_url": feed_url,
                                "snippet": snippet,
                            }
                        )
                except Exception:
                    parsed_entries = []
            if not parsed_entries:
                parsed_entries = list_posts_from_rss_et(feed_url, limit_per_feed)
            feed_entries = parsed_entries
            _rss_feed_cache[feed_url] = {"ts": now_ts, "entries": feed_entries}

        for row in feed_entries[: max(1, int(limit_per_feed or 1))]:
            url = str(row.get("url") or "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            results.append(
                {
                    "title": str(row.get("title") or "Untitled"),
                    "url": url,
                    "source": str(row.get("source") or feed_url),
                    "feed_url": str(row.get("feed_url") or feed_url),
                    "snippet": str(row.get("snippet") or ""),
                }
            )
    return results


def extract_readable_text_from_html(doc_html: str) -> str:
    raw = doc_html or ""
    if not raw:
        return ""

    if trafilatura is not None:
        try:
            extracted = trafilatura.extract(raw, include_comments=False, include_tables=False)
            text = re.sub(r"\s+", " ", str(extracted or "")).strip()
            if text:
                return text
        except Exception:
            pass

    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.extract()
    chunks = []
    for tag in soup.find_all(["h1", "h2", "h3", "p", "li"]):
        txt = tag.get_text(" ", strip=True)
        if txt:
            chunks.append(txt)
    return re.sub(r"\s+", " ", " ".join(chunks)).strip()


def fetch_article_text(url: str) -> str:
    if trafilatura is not None:
        try:
            downloaded = trafilatura.fetch_url(url)
            if downloaded:
                text = extract_readable_text_from_html(downloaded)
                if text:
                    return text
        except Exception:
            pass

    try:
        resp = requests.get(url, timeout=20, headers=browser_like_headers())
        resp.raise_for_status()
    except Exception:
        return ""
    return extract_readable_text_from_html(resp.text)


def is_allowed_domain(url: str) -> Tuple[bool, str]:
    try:
        domain = (urlparse(url).netloc or "").lower()
        if domain in ALLOWED_SCRAPE_DOMAINS:
            return True, domain
        for allowed in ALLOWED_SCRAPE_DOMAINS:
            base = allowed[4:] if allowed.startswith("www.") else allowed
            if domain == base or domain.endswith(f".{base}"):
                return True, domain
        return False, domain
    except Exception:
        return False, ""


def is_recommendation_url_scrapable(url: str) -> bool:
    key = (url or "").strip()
    if not key:
        return False
    if key in _recommendation_scrape_cache:
        return _recommendation_scrape_cache[key]

    try:
        allowed, _domain = is_allowed_domain(key)
        if not allowed:
            _recommendation_scrape_cache[key] = False
            return False
        resp = requests.get(key, headers=browser_like_headers(), timeout=10)
        if not resp.ok:
            _recommendation_scrape_cache[key] = False
            return False
        text_preview = (resp.text or "")[:4000].lower()
        blocked_markers = [
            "captcha",
            "forbidden",
            "access denied",
            "just a moment",
            "member-only story",
            "this story is for members",
            "become a member",
            "sign in to continue",
            "unlock this story",
            "paywall",
        ]
        if not text_preview or any(m in text_preview for m in blocked_markers):
            _recommendation_scrape_cache[key] = False
            return False

        article_text = extract_readable_text_from_html(resp.text)
        ok = len(article_text) >= 350
        _recommendation_scrape_cache[key] = ok
        return ok
    except Exception:
        _recommendation_scrape_cache[key] = False
        return False


def search_blog_suggestions(topic: str, query: str) -> List[Dict[str, Any]]:
    q = (query or topic or "learning").strip()
    feed_urls = get_blog_rss_feeds()
    posts = list_posts_from_rss(feed_urls, limit_per_feed=8)
    if not posts:
        return []

    ranked: List[Tuple[int, Dict[str, Any]]] = []
    for post in posts:
        url = str(post.get("url") or "").strip()
        feed_url = str(post.get("feed_url") or "").strip()
        if not url.startswith("http"):
            continue
        if not is_first_party_feed_link(feed_url, url):
            continue
        allowed, _domain = is_allowed_domain(url)
        if not allowed:
            continue
        title = str(post.get("title") or "Article")
        snippet = str(post.get("snippet") or "")
        if not is_post_topic_aligned(topic, title, snippet, url):
            continue
        topic_score = overlap_score(f"{title} {snippet}", topic)
        query_score = overlap_score(f"{title} {snippet}", q)
        score = (
            topic_score * 5
            + query_score * 2
            + overlap_score((urlparse(url).path or "").replace("/", " "), topic) * 2
        )
        ranked.append((score, {**post, "title": title, "snippet": snippet}))

    ranked.sort(key=lambda x: x[0], reverse=True)
    blogs: List[Dict[str, Any]] = []
    for _score, item in ranked[:14]:
        url = str(item.get("url") or "").strip()
        if not is_recommendation_url_scrapable(url):
            continue
        blogs.append(
            {
                "title": str(item.get("title") or "Article"),
                "url": url,
                "source": str(item.get("source") or "RSS"),
                "snippet": str(item.get("snippet") or ""),
            }
        )
        if len(blogs) >= 4:
            break

    if not blogs:
        return []

    blogs = sorted(
        blogs,
        key=lambda b: overlap_score(b.get("title", ""), q) + overlap_score(b.get("snippet", ""), topic),
        reverse=True,
    )
    return blogs[:4]


def build_resource_recommendations(topic: str, history: List[Dict[str, Any]], source_hint: str = "") -> Dict[str, Any]:
    query = build_recommendation_query(topic, history)
    query = enrich_recommendation_query(query, source_hint)
    blogs = search_blog_suggestions(topic, query)
    return {"query": query, "videos": [], "blogs": blogs}


def scrape_and_extract_text(url: str) -> str:
    text = fetch_article_text(url)
    if not text:
        raise RuntimeError("Could not extract readable article text")
    return text[:12000]
