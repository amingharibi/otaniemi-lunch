"""High-accuracy food photograph fetcher using Bing Image Search with culinary scoring."""

from __future__ import annotations

import html
import json
import os
import re
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
CACHE_PATH = os.path.join(CACHE_DIR, "images_cache.json")
_LOCK = threading.Lock()
_CACHE: dict[str, dict] | None = None

_WATERMARK_DOMAINS_RE = re.compile(
    r"(?:shutterstock|istockphoto|alamy|123rf|dreamstime|vecteezy|depositphotos|"
    r"gettyimages|stock\.adobe|bigstock|canstock|freepik)",
    re.IGNORECASE,
)

_BAD_TITLE_RE = re.compile(
    r"\b(?:"
    r"raw|uncooked|package|packaging|supermarket|grocery|nutrition\s+label|"
    r"infographic|chart|clipart|vector|cartoon|drawing|illustration|logo|icon|"
    r"menu\s+template|book\s+cover|poster|diagram|flag|map|coat\s+of\s+arms|svg"
    r")\b",
    re.IGNORECASE,
)

_MEAT_WORDS_RE = re.compile(
    r"\b(?:"
    r"pork|bacon|ham|chorizo|salami|sausage|beef|steak|chicken|turkey|duck|"
    r"eel|fish|salmon|tuna|shrimp|prawn|meat|lamb|prosciutto|pepperoni"
    r")\b",
    re.IGNORECASE,
)

_RECIPE_BLOG_WORDS_RE = re.compile(
    r"\b(?:"
    r"recipe|kitchen|food|cook|cooked|delicious|tasty|allrecipes|bbcgoodfood|"
    r"seriouseats|bonappetit|bowl|plate|homemade|dinner|lunch|meal"
    r")\b",
    re.IGNORECASE,
)

_VEG_MARKER_RE = re.compile(
    r"\b(?:tofu|falafel|lentil|bean|vegetable|veggie|vegetarian|vegan|halloumi|feta|paneer|chickpea|quorn|soy)\b",
    re.IGNORECASE,
)

_NOISE_WORDS_RE = re.compile(
    r"\b(?:"
    r"finnish|house|traditional|student|breads|otaniemi|daily\s+salad|"
    r"today's|waves's|waves|maukas|style|spiced|"
    r"10\.30[-–]19\.00|10\.30[-–]18\.00|1\s*file\s*per\s*portion"
    r")\b",
    re.IGNORECASE,
)

_BING_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _load_cache() -> dict[str, dict]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    os.makedirs(CACHE_DIR, exist_ok=True)
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    _CACHE = data
                    return _CACHE
        except Exception:
            pass
    _CACHE = {}
    return _CACHE


def _save_cache() -> None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = _load_cache()
    tmp = CACHE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CACHE_PATH)


def build_food_query(title_en: str, category: str = "", is_veg: bool = False) -> str:
    """Build a highly specific culinary image query for accurate cooked food photos."""
    raw = (title_en or "").strip()
    low = raw.lower()

    # Exact Nordic/Finnish dish query mappings for best accuracy
    if "pea soup" in low or "hernekeitto" in low:
        return "vegetarian green split pea soup bowl" if is_veg else "Finnish split pea soup hernekeitto bowl"
    if "subway" in low:
        return "Subway submarine sandwich"
    if "pyttipannu" in low:
        return "pyttipannu hash fried egg"
    if "pancake" in low:
        return "Finnish oven pancake jam whipped cream"
    if "quark" in low:
        flavor = "peach" if "peach" in low else ("blueberry" if "blueberry" in low else "berry")
        return f"{flavor} quark yogurt dessert bowl"
    if "kissel" in low:
        return "berry kissel whipped cream dessert"
    if "marianne" in low or "mint-chocolate" in low:
        return "mint chocolate mousse dessert"
    if "glögi" in low or "mulled spice" in low:
        return "spiced berry mousse dessert"

    # General cleaning preserving the meaningful dish description
    q = re.sub(r"\([^)]*\)", " ", raw)
    q = re.sub(r"\b(?:G|L|M|VL|Veg|VEG|KA|KO|SO|VS|PA|PÄ|SE|K)\b", " ", q)
    q = _NOISE_WORDS_RE.sub(" ", q)
    q = re.sub(r"\bqourn\b|\bquorn\b", "vegetable", q, flags=re.IGNORECASE)
    q = re.sub(r"\bhärkis\b|\bfava\s+bean\s+protein\b", "fava bean", q, flags=re.IGNORECASE)
    q = re.sub(r"[^A-Za-z0-9\s-]", " ", q)
    words = [w for w in q.split() if len(w) > 1]
    base = " ".join(words[:7]).strip() or "lunch dish"

    if is_veg and not _VEG_MARKER_RE.search(base):
        base = f"vegetarian {base}"

    cat_low = (category or "").lower()
    if "mousse" in low and "mousse" in base.lower():
        suffix = "dessert"
    elif "soup" in cat_low or "salad" in cat_low or "dessert" in cat_low:
        suffix = "food"
    else:
        suffix = "cooked dish recipe"

    return f"{base} {suffix}".strip()


def google_images_link(title_en: str) -> str:
    q = build_food_query(title_en)
    return "https://www.google.com/search?tbm=isch&q=" + urllib.parse.quote(q)


def _extract_dish_keywords(title_en: str) -> list[str]:
    clean = re.sub(r"\([^)]*\)", " ", (title_en or "").lower())
    clean = re.sub(r"[^a-z0-9\s]", " ", clean)
    stop = {
        "with", "and", "the", "for", "style", "organic", "finnish", "house",
        "daily", "salad", "dish", "recipe", "cooked", "food", "per", "portion",
        "in", "on", "of", "pp", "kpl",
    }
    return [w for w in clean.split() if len(w) > 2 and w not in stop]


def _score_bing_candidate(
    idx: int,
    obj: dict,
    dish_keywords: list[str],
    is_veg: bool,
) -> float | None:
    turl = obj.get("turl") or ""
    murl = obj.get("murl") or ""
    purl = obj.get("purl") or ""
    title = obj.get("t") or ""

    if not turl.startswith("http"):
        return None
    if _WATERMARK_DOMAINS_RE.search(murl) or _WATERMARK_DOMAINS_RE.search(purl):
        return None
    if _BAD_TITLE_RE.search(title) or _BAD_TITLE_RE.search(murl):
        return None
    if is_veg and (_MEAT_WORDS_RE.search(title) or _MEAT_WORDS_RE.search(murl)):
        return None

    score = max(0.0, 5.0 - idx * 0.45)
    title_low = title.lower()
    for kw in dish_keywords:
        if kw in title_low:
            score += 3.0

    if _RECIPE_BLOG_WORDS_RE.search(title) or _RECIPE_BLOG_WORDS_RE.search(purl):
        score += 2.0

    # Prefer balanced / landscape aspect ratios in Bing thumbnail IDs
    if any(code in turl for code in ("HaE7", "HaE8", "HaFj", "HaFW", "HaEK", "HaEo", "HaHa", "HaFb")):
        score += 2.0

    return score


def _search_bing(query: str, title_en: str, is_veg: bool = False) -> dict | None:
    try:
        url = (
            "https://www.bing.com/images/async?q="
            + urllib.parse.quote(query)
            + "&first=1&count=12&adlt=moderate&qft=+filterui:photo-photo"
        )
        req = urllib.request.Request(url, headers=_BING_HEADERS)
        with urllib.request.urlopen(req, timeout=9) as resp:
            page_html = resp.read().decode("utf-8", "ignore")

        raw_matches = re.findall(r'm="(\{[^"]*turl[^"]*\})"', page_html)
        if not raw_matches:
            return None

        dish_keywords = _extract_dish_keywords(title_en)
        best_score = -1.0
        best_url = ""

        for idx, raw in enumerate(raw_matches[:12]):
            try:
                obj = json.loads(html.unescape(raw))
            except Exception:
                continue
            sc = _score_bing_candidate(idx, obj, dish_keywords, is_veg=is_veg)
            if sc is not None and sc > best_score:
                best_score = sc
                best_url = obj["turl"]

        if best_url:
            return {"url": best_url, "source": "Bing Images", "query": query}
    except Exception:
        pass
    return None


def _search_wikimedia(query: str, exclude_meat: bool = False) -> dict | None:
    try:
        url = (
            "https://commons.wikimedia.org/w/api.php"
            f"?action=query&generator=search&gsrnamespace=6"
            f"&gsrsearch={urllib.parse.quote(query + ' filetype:bitmap')}"
            "&gsrlimit=6&prop=imageinfo&iiprop=url|mime|size&iiurlwidth=480&format=json"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "OtaniemiLunchBoard/1.0"})
        with urllib.request.urlopen(req, timeout=7) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        pages = (data.get("query") or {}).get("pages") or {}
        for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
            title = page.get("title", "")
            if _BAD_TITLE_RE.search(title):
                continue
            if exclude_meat and _MEAT_WORDS_RE.search(title):
                continue
            ii = (page.get("imageinfo") or [{}])[0]
            if ii.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
                continue
            if (ii.get("width") or 0) < 200:
                continue
            img_url = ii.get("thumburl") or ii.get("url")
            if img_url:
                return {"url": img_url, "source": "Wikimedia Commons", "query": query}
    except Exception:
        pass
    return None


def _search_openverse(query: str, exclude_meat: bool = False) -> dict | None:
    try:
        url = (
            "https://api.openverse.org/v1/images/"
            f"?q={urllib.parse.quote(query + ' food')}&page_size=5&mature=false"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "OtaniemiLunchBoard/1.0"})
        with urllib.request.urlopen(req, timeout=7) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for item in data.get("results") or []:
            thumb = item.get("thumbnail") or item.get("url")
            title = item.get("title") or ""
            if not thumb or _BAD_TITLE_RE.search(title):
                continue
            if exclude_meat and _MEAT_WORDS_RE.search(title):
                continue
            return {"url": thumb, "source": "Openverse", "query": query}
    except Exception:
        pass
    return None


def fetch_dish_image(title_en: str, category: str = "", is_veg: bool = False) -> dict:
    """Return an accurate food image URL for a dish, cached on disk."""
    query = build_food_query(title_en, category=category, is_veg=is_veg)
    key = f"bing:{'veg:' if is_veg else ''}{query.lower()}"

    with _LOCK:
        cache = _load_cache()
        if key in cache and cache[key].get("url"):
            return {
                **cache[key],
                "google_images_url": google_images_link(title_en),
            }

    result = _search_bing(query, title_en=title_en, is_veg=is_veg)

    # Fallback: retry Bing with relaxed veg exclusion if all candidates were filtered out
    if not result and is_veg:
        result = _search_bing(query, title_en=title_en, is_veg=False)

    # Last-resort fallbacks: Wikimedia Commons / Openverse
    if not result:
        short_q = " ".join(_extract_dish_keywords(title_en)[:4]) or query
        result = _search_wikimedia(short_q, exclude_meat=is_veg) or _search_openverse(short_q, exclude_meat=is_veg)

    if not result:
        result = {"url": "", "source": "none", "query": query}

    with _LOCK:
        cache = _load_cache()
        if result["url"]:
            cache[key] = result
            _save_cache()

    return {
        **result,
        "google_images_url": google_images_link(title_en),
    }


def enrich_dishes_with_images(dishes: list[dict], max_workers: int = 6) -> None:
    """Populate image_url, image_source, and google_images_url concurrently."""
    unique_items: dict[tuple[str, str, bool], str] = {}
    for d in dishes:
        t = d.get("title_en") or ""
        if t:
            cat = d.get("category") or ""
            is_veg = d.get("protein_type") in ("Vegan", "Vegetarian")
            unique_items[(t, cat, is_veg)] = t

    results: dict[tuple[str, str, bool], dict] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(fetch_dish_image, t, cat, veg): (t, cat, veg)
            for (t, cat, veg) in unique_items
        }
        for fut, key in futures.items():
            try:
                results[key] = fut.result()
            except Exception:
                results[key] = {
                    "url": "",
                    "source": "none",
                    "query": build_food_query(key[0], key[1], key[2]),
                    "google_images_url": google_images_link(key[0]),
                }

    for d in dishes:
        t = d.get("title_en", "")
        cat = d.get("category") or ""
        is_veg = d.get("protein_type") in ("Vegan", "Vegetarian")
        info = results.get((t, cat, is_veg))
        if info:
            d["image_url"] = info.get("url", "")
            d["image_source"] = info.get("source", "")
            d["image_query"] = info.get("query", "")
            d["google_images_url"] = info.get("google_images_url", "")
        else:
            d["image_url"] = ""
            d["image_source"] = ""
            d["image_query"] = ""
            d["google_images_url"] = google_images_link(t)
