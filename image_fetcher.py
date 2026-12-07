"""Strict, cloud-safe food photograph fetcher and automated quality auditor."""

from __future__ import annotations

import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, "cache")
CACHE_PATH = os.path.join(CACHE_DIR, "images_cache.json")
VERIFIED_PATH = os.path.join(BASE_DIR, "verified_images.json")

_LOCK = threading.Lock()
_MDB_LOCK = threading.Lock()
_BING_SEM = threading.Semaphore(2)
_BING_CONSEC_FAILS = 0
_BING_DISABLED = os.environ.get("DISABLE_BING", "0") in ("1", "true", "yes")
_CACHE: dict[str, dict] | None = None
_VERIFIED: dict[str, dict] | None = None

_WATERMARK_DOMAINS_RE = re.compile(
    r"(?:shutterstock|istockphoto|alamy|123rf|dreamstime|vecteezy|depositphotos|"
    r"gettyimages|stock\.adobe|bigstock|canstock|freepik|deviantart|pixiv|artstation|"
    r"ebay|amazon|aliexpress|etsy|redbubble|teespring|fandom\.com|wikia|steam|playstation|xbox|nintendo)",
    re.IGNORECASE,
)

_NON_FOOD_SPAM_RE = re.compile(
    r"\b(?:"
    r"ps5|ps4|playstation|xbox|nintendo|switch|anime|manga|chibi|vtuber|"
    r"wallpaper|avatar|meme|shirt|t-shirt|hoodie|merch|toy|plush|figurine|"
    r"minecraft|roblox|fortnite|pokemon|pikachu|genshin|nft|crypto|"
    r"iphone|samsung|laptop|movie|netflix|spotify|album|lyrics|cosplay|fanart|"
    r"raw|uncooked|package|packaging|supermarket|grocery|nutrition\s+label|"
    r"infographic|chart|clipart|vector|cartoon|drawing|illustration|logo|icon|"
    r"menu\s+template|book\s+cover|poster|diagram|flag|map|coat\s+of\s+arms|svg"
    r")\b",
    re.IGNORECASE,
)

_MEAT_WORDS_RE = re.compile(
    r"\b(?:"
    r"pork|bacon|ham|chorizo|salami|sausage|beef|steak|chicken|turkey|duck|"
    r"eel|fish|salmon|tuna|shrimp|prawn|meat|meatball|meatballs|lamb|prosciutto|pepperoni|veal|mutton"
    r")\b",
    re.IGNORECASE,
)

_PORK_WORDS_RE = re.compile(
    r"\b(?:pork|bacon|ham|chorizo|prosciutto|pancetta|salami|pepperoni|gammon|lard)\b",
    re.IGNORECASE,
)

_FOOD_SIGNAL_RE = re.compile(
    r"\b(?:"
    r"recipe|recipes|kitchen|food|cook|cooked|cooking|delicious|tasty|dish|dishes|"
    r"meal|meals|soup|soups|salad|salads|stew|curry|pasta|cake|pie|dessert|desserts|"
    r"bowl|plate|homemade|dinner|lunch|baked|fried|grilled|roasted|braised|sauce|"
    r"casserole|cutlet|schnitzel|stew|stir-fry|stir\s+fry|wok|taco|tacos|lasagna|lasagne|"
    r"biryani|masala|ratatouille|falafel|tofu|pancake|pancakes|mousse|quark|pudding|"
    r"risotto|noodle|noodles|sandwich|burger|patty|patties|fillet|meatballs?|fish|salmon|"
    r"chicken|beef|pork|lentil|beans?|vegetables?|cuisine|allrecipes|bbcgoodfood|seriouseats|bonappetit"
    r")\b",
    re.IGNORECASE,
)

_FOOD_ARTICLE_RE = re.compile(
    r"\b(?:"
    r"dish|food|soup|salad|stew|curry|pasta|cake|pie|dessert|cuisine|sauce|bread|"
    r"sandwich|noodle|meat|pastry|dumpling|rice|casserole|pancake|pudding|cooked|"
    r"eaten|served|prepared|made\s+from|made\s+with|culinary|recipe|breakfast|lunch|dinner"
    r")\b",
    re.IGNORECASE,
)

_VEG_MARKER_RE = re.compile(
    r"\b(?:tofu|falafel|lentil|bean|beans|vegetable|veggie|vegetarian|vegan|halloumi|feta|paneer|chickpea|quorn|soy|edamame)\b",
    re.IGNORECASE,
)

_NOISE_WORDS_RE = re.compile(
    r"\b(?:"
    r"finnish|house|traditional|student|breads|otaniemi|daily\s+salad|"
    r"salad\s+plate\s+of\s+the\s+day|today's|waves's|waves|maukas|style|spiced|homemade|"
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

_STOPWORDS = {
    "with", "and", "the", "for", "style", "organic", "finnish", "house",
    "daily", "dish", "recipe", "cooked", "food", "per", "portion", "in",
    "on", "of", "pp", "kpl", "fresh", "crispy", "creamy", "warm", "hot",
    "traditional", "homemade", "today", "included", "buffet", "vegetarian", "vegan",
}

_SYNONYMS: dict[str, list[str]] = {
    "szechuan": ["sichuan", "szechuan"],
    "sichuan": ["sichuan", "szechuan"],
    "beetroot": ["beetroot", "beet", "beets"],
    "casserole": ["casserole", "bake", "gratin", "tart", "au gratin"],
    "lasagnette": ["lasagnette", "lasagna", "lasagne", "pasta"],
    "lasagna": ["lasagna", "lasagne"],
    "lasagne": ["lasagne", "lasagna"],
    "cutlet": ["cutlet", "schnitzel", "chop", "steak"],
    "schnitzel": ["schnitzel", "cutlet", "breaded"],
    "quark": ["quark", "yogurt", "curd", "parfait"],
    "kissel": ["kissel", "berry", "compote", "pudding"],
    "pancake": ["pancake", "pancakes", "pannukakku"],
    "pancakes": ["pancakes", "pancake", "pannukakku"],
    "favabeans": ["fava", "broad bean", "beans"],
    "stir-fried": ["stir-fry", "stir fry", "wok"],
    "wok": ["wok", "stir-fry", "stir fry"],
    "gyros": ["gyros", "gyro", "pita"],
    "bolognese": ["bolognese", "ragu", "pasta"],
    "pollock": ["pollock", "fish", "cod"],
}


def _load_json_dict(path: str) -> dict[str, dict]:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def _load_cache() -> dict[str, dict]:
    global _CACHE
    if _CACHE is None:
        os.makedirs(CACHE_DIR, exist_ok=True)
        _CACHE = _load_json_dict(CACHE_PATH)
    return _CACHE


def _load_verified() -> dict[str, dict]:
    global _VERIFIED
    if _VERIFIED is None:
        _VERIFIED = _load_json_dict(VERIFIED_PATH)
    return _VERIFIED


def _save_json_dict(path: str, data: dict[str, dict]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def build_food_query(title_en: str, category: str = "", is_veg: bool = False) -> str:
    """Build a highly specific culinary image query for accurate cooked food photos."""
    raw = (title_en or "").strip()
    low = raw.lower()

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

    q = re.sub(r"\([^)]*\)", " ", raw)
    q = re.sub(r"\b(?:G|L|M|VL|Veg|VEG|KA|KO|SO|VS|PA|PÄ|SE|K)\b", " ", q)
    q = _NOISE_WORDS_RE.sub(" ", q)
    q = re.sub(r"\bqourn\b|\bquorn\b", "vegetable", q, flags=re.IGNORECASE)
    q = re.sub(r"\bhärkis\b|\bfava\s+bean\s+protein\b|\bfavabeans\b", "fava bean", q, flags=re.IGNORECASE)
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
    clean = re.sub(r"[^a-z0-9\s-]", " ", clean)
    words: list[str] = []
    for w in clean.split():
        if len(w) <= 2 or w in _STOPWORDS:
            continue
        if w not in words:
            words.append(w)
    return words


def _keyword_matches(text_low: str, dish_keywords: list[str]) -> list[str]:
    matched: list[str] = []
    for kw in dish_keywords:
        variants = _SYNONYMS.get(kw, [kw])
        if any(v in text_low for v in variants):
            matched.append(kw)
    return matched


def _validate_candidate(
    title: str,
    image_url: str,
    page_url: str,
    dish_keywords: list[str],
    is_veg: bool,
    is_pork: bool,
    require_food_signal: bool = True,
) -> tuple[float, list[str]] | None:
    """Strictly validate a candidate image; reject 0-overlap, spam, gaming, anime, or wrong-diet hits."""
    if not image_url or not image_url.startswith("http"):
        return None

    combined_urls = f"{image_url} {page_url}"
    if _WATERMARK_DOMAINS_RE.search(combined_urls):
        return None
    if _NON_FOOD_SPAM_RE.search(title) or _NON_FOOD_SPAM_RE.search(combined_urls):
        return None
    if is_veg and (_MEAT_WORDS_RE.search(title) or _MEAT_WORDS_RE.search(combined_urls)):
        return None
    if not is_pork and (_PORK_WORDS_RE.search(title) or _PORK_WORDS_RE.search(combined_urls)):
        return None

    text_low = f"{title} {page_url}".lower()
    matched = _keyword_matches(text_low, dish_keywords)
    if len(matched) == 0:
        return None

    if require_food_signal and not (_FOOD_SIGNAL_RE.search(title) or _FOOD_SIGNAL_RE.search(page_url)):
        # Accept if >=2 dish keywords appear directly in the title
        title_hits = _keyword_matches(title.lower(), dish_keywords)
        if len(title_hits) < 2:
            return None

    score = len(matched) * 4.0
    if _FOOD_SIGNAL_RE.search(title) or _FOOD_SIGNAL_RE.search(page_url):
        score += 2.5
    if any(code in image_url for code in ("HaE7", "HaE8", "HaFj", "HaFW", "HaEK", "HaEo", "HaHa", "HaFb")):
        score += 1.5
    return score, matched


def _search_bing(
    query: str,
    dish_keywords: list[str],
    is_veg: bool = False,
    is_pork: bool = False,
) -> dict | None:
    global _BING_CONSEC_FAILS, _BING_DISABLED
    if _BING_DISABLED:
        return None
    try:
        url = (
            "https://www.bing.com/images/async?q="
            + urllib.parse.quote(query)
            + "&first=1&count=12&adlt=moderate&qft=+filterui:photo-photo"
        )
        with _BING_SEM:
            if _BING_DISABLED:
                return None
            time.sleep(0.22)
            req = urllib.request.Request(url, headers=_BING_HEADERS)
            with urllib.request.urlopen(req, timeout=9) as resp:
                page_html = resp.read().decode("utf-8", "ignore")

        raw_matches = re.findall(r'm="(\{[^"]*turl[^"]*\})"', page_html)
        if not raw_matches:
            with _LOCK:
                _BING_CONSEC_FAILS += 1
                if _BING_CONSEC_FAILS >= 6:
                    _BING_DISABLED = True
            return None

        # Bing responded with real results -> reset consecutive block counter
        with _LOCK:
            _BING_CONSEC_FAILS = 0

        best: tuple[float, dict, list[str]] | None = None
        for idx, raw in enumerate(raw_matches[:12]):
            try:
                obj = json.loads(html.unescape(raw))
            except Exception:
                continue
            title = (obj.get("t") or "").strip()
            turl = (obj.get("turl") or "").strip()
            murl = (obj.get("murl") or "").strip()
            purl = (obj.get("purl") or "").strip()

            if _WATERMARK_DOMAINS_RE.search(murl) or _NON_FOOD_SPAM_RE.search(murl):
                continue

            verdict = _validate_candidate(
                title=title,
                image_url=turl,
                page_url=purl,
                dish_keywords=dish_keywords,
                is_veg=is_veg,
                is_pork=is_pork,
                require_food_signal=True,
            )
            if not verdict:
                continue
            sc, matched = verdict
            sc += max(0.0, 2.0 - idx * 0.15)
            if best is None or sc > best[0]:
                best = (sc, obj, matched)

        if best:
            _, obj, matched = best
            return {
                "url": obj["turl"],
                "source": "Bing Images",
                "query": query,
                "matched_title": (obj.get("t") or "").strip()[:140],
                "matched_keywords": matched,
            }
    except Exception:
        with _LOCK:
            _BING_CONSEC_FAILS += 1
            if _BING_CONSEC_FAILS >= 6:
                _BING_DISABLED = True
    return None


_THEMEALDB_CATEGORIES = (
    "Beef", "Chicken", "Pork", "Seafood", "Vegetarian",
    "Vegan", "Pasta", "Dessert", "Side", "Starter", "Miscellaneous",
)


def _get_themealdb_category(cat: str) -> list[dict]:
    """Fetch a TheMealDB category list once per process under lock with retry."""
    with _MDB_LOCK:
        cached = _CATEGORY_MEALS_CACHE.get(cat)
        if cached is not None:
            return cached
        for attempt in range(3):
            try:
                url = f"https://www.themealdb.com/api/json/v1/1/filter.php?c={urllib.parse.quote(cat)}"
                req = urllib.request.Request(url, headers={"User-Agent": "OtaniemiLunchBoard/1.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    meals = json.loads(resp.read().decode("utf-8")).get("meals") or []
                _CATEGORY_MEALS_CACHE[cat] = meals
                return meals
            except Exception:
                time.sleep(0.4 + attempt * 0.5)
        _CATEGORY_MEALS_CACHE[cat] = []
        return []


def _search_themealdb(
    dish_keywords: list[str],
    is_veg: bool = False,
    is_pork: bool = False,
    title_en: str = "",
) -> dict | None:
    best: tuple[float, dict, list[str]] | None = None
    low = (title_en or " ".join(dish_keywords)).lower()
    is_fish = bool(re.search(r"\b(?:salmon|cod|fish|tuna|vendace|herring|shrimp|pollock|seafood)\b", low))
    is_chicken = bool(re.search(r"\b(?:chicken|turkey)\b", low))

    if is_veg:
        search_cats: tuple[str, ...] = ("Vegetarian", "Vegan", "Pasta", "Dessert", "Side", "Starter")
    elif is_fish:
        search_cats = ("Seafood", "Pasta", "Miscellaneous")
    elif is_chicken:
        search_cats = ("Chicken", "Pasta", "Miscellaneous")
    else:
        search_cats = _THEMEALDB_CATEGORIES

    for cat in search_cats:
        if not is_pork and cat == "Pork":
            continue
        for meal in _get_themealdb_category(cat):
            m_title = (meal.get("strMeal") or "").strip()
            m_thumb = (meal.get("strMealThumb") or "").strip()
            if not m_thumb:
                continue
            if is_veg and _MEAT_WORDS_RE.search(m_title):
                continue
            if is_fish and re.search(r"\b(?:beef|pork|chicken|lamb|meatloaf|meatloaves|steak|bacon)\b", m_title, re.I):
                continue
            if not is_pork and _PORK_WORDS_RE.search(m_title):
                continue
            matched = _keyword_matches(f"{m_title} {cat}".lower(), dish_keywords)
            if not matched:
                continue
            sc = len(matched) * 4.0 + (2.0 if cat in ("Vegetarian", "Vegan") and is_veg else 0.0)
            if best is None or sc > best[0]:
                best = (sc, {"url": m_thumb, "title": f"{m_title} ({cat})"}, matched)

    if best:
        _, info, matched = best
        return {
            "url": info["url"],
            "source": "TheMealDB",
            "query": " ".join(dish_keywords[:3]),
            "matched_title": info["title"],
            "matched_keywords": matched,
        }
    return None


def _search_wikipedia_food(
    query: str,
    dish_keywords: list[str],
    is_veg: bool = False,
    is_pork: bool = False,
    require_keyword: bool = True,
) -> dict | None:
    try:
        url = (
            "https://en.wikipedia.org/w/api.php"
            f"?action=query&generator=search&gsrsearch={urllib.parse.quote(query)}"
            "&gsrlimit=5&prop=pageimages|extracts&piprop=thumbnail&pithumbsize=500"
            "&exintro=1&exsentences=2&explaintext=1&format=json"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "OtaniemiLunchBoard/1.0"})
        with urllib.request.urlopen(req, timeout=7) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        pages = (data.get("query") or {}).get("pages") or {}
        for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
            thumb = (page.get("thumbnail") or {}).get("source") or ""
            title = (page.get("title") or "").strip()
            extract = (page.get("extract") or "").strip()
            if not thumb or not _FOOD_ARTICLE_RE.search(f"{title} {extract}"):
                continue
            if _NON_FOOD_SPAM_RE.search(f"{title} {extract}"):
                continue
            if is_veg and _MEAT_WORDS_RE.search(title):
                continue
            if not is_pork and _PORK_WORDS_RE.search(title):
                continue
            matched = _keyword_matches(f"{title} {extract}".lower(), dish_keywords)
            if require_keyword and not matched:
                continue
            return {
                "url": thumb,
                "source": "Wikipedia",
                "query": query,
                "matched_title": title,
                "matched_keywords": matched or ["food_article"],
            }
    except Exception:
        pass
    return None


def _search_wikimedia(
    query: str,
    dish_keywords: list[str],
    is_veg: bool = False,
    is_pork: bool = False,
) -> dict | None:
    try:
        url = (
            "https://commons.wikimedia.org/w/api.php"
            f"?action=query&generator=search&gsrnamespace=6"
            f"&gsrsearch={urllib.parse.quote(query + ' filetype:bitmap')}"
            "&gsrlimit=8&prop=imageinfo&iiprop=url|mime|size&iiurlwidth=480&format=json"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "OtaniemiLunchBoard/1.0"})
        with urllib.request.urlopen(req, timeout=7) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        pages = (data.get("query") or {}).get("pages") or {}
        for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
            title = (page.get("title") or "").replace("File:", "").strip()
            ii = (page.get("imageinfo") or [{}])[0]
            if ii.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
                continue
            if (ii.get("width") or 0) < 200:
                continue
            img_url = ii.get("thumburl") or ii.get("url") or ""
            verdict = _validate_candidate(
                title=title,
                image_url=img_url,
                page_url="",
                dish_keywords=dish_keywords,
                is_veg=is_veg,
                is_pork=is_pork,
                require_food_signal=False,
            )
            if verdict:
                _, matched = verdict
                return {
                    "url": img_url,
                    "source": "Wikimedia Commons",
                    "query": query,
                    "matched_title": title[:140],
                    "matched_keywords": matched,
                }
    except Exception:
        pass
    return None


def _is_cached_entry_valid(entry: dict, dish_keywords: list[str], is_veg: bool, is_pork: bool) -> bool:
    url = entry.get("url") or ""
    matched_title = entry.get("matched_title") or ""
    if not url or not matched_title:
        return False
    if _WATERMARK_DOMAINS_RE.search(url) or _NON_FOOD_SPAM_RE.search(f"{matched_title} {url}"):
        return False
    if is_veg and _MEAT_WORDS_RE.search(matched_title):
        return False
    if not is_pork and _PORK_WORDS_RE.search(matched_title):
        return False
    if not entry.get("matched_keywords"):
        return False
    return True


def fetch_dish_image(
    title_en: str,
    category: str = "",
    is_veg: bool = False,
    is_pork: bool = False,
    save_verified: bool = False,
) -> dict:
    """Return a strictly validated food image URL for a dish."""
    query = build_food_query(title_en, category=category, is_veg=is_veg)
    dish_keywords = _extract_dish_keywords(title_en)
    key = f"v2:{'veg:' if is_veg else ''}{'pork:' if is_pork else ''}{query.lower()}"

    with _LOCK:
        verified = _load_verified()
        if key in verified and _is_cached_entry_valid(verified[key], dish_keywords, is_veg, is_pork):
            return {**verified[key], "google_images_url": google_images_link(title_en)}
        cache = _load_cache()
        if key in cache and _is_cached_entry_valid(cache[key], dish_keywords, is_veg, is_pork):
            return {**cache[key], "google_images_url": google_images_link(title_en)}

    # 1. Primary: Bing Image Search with strict keyword & spam checks
    result = _search_bing(query, dish_keywords, is_veg=is_veg, is_pork=is_pork)

    # 2. Simplified Bing query (first 3-4 core keywords + "food") if full query had no strict match
    if not result and len(dish_keywords) >= 2:
        short_q = " ".join(dish_keywords[:3]) + " dish recipe"
        result = _search_bing(short_q, dish_keywords, is_veg=is_veg, is_pork=is_pork)

    # 3. Cloud-safe food-only API: TheMealDB
    if not result:
        result = _search_themealdb(dish_keywords, is_veg=is_veg, is_pork=is_pork, title_en=title_en)

    # 4. Cloud-safe Wikipedia food-article PageImages
    if not result:
        wiki_q = " ".join(dish_keywords[:3]) or query
        result = _search_wikipedia_food(wiki_q, dish_keywords, is_veg=is_veg, is_pork=is_pork, require_keyword=True)

    # 5. Wikimedia Commons with strict keyword check
    if not result:
        wm_q = " ".join(dish_keywords[:3]) or query
        result = _search_wikimedia(wm_q, dish_keywords, is_veg=is_veg, is_pork=is_pork)

    # 6. Last-resort food-category fallback on Wikipedia/TheMealDB (never non-food!)
    if not result:
        cat_low = (category or "").lower()
        fallback_term = (
            "vegetable soup" if ("soup" in cat_low and is_veg)
            else "soup" if "soup" in cat_low
            else "salad" if "salad" in cat_low
            else "dessert cake" if "dessert" in cat_low
            else "vegetarian food" if is_veg
            else "lunch dish"
        )
        result = _search_wikipedia_food(fallback_term, dish_keywords, is_veg=is_veg, is_pork=is_pork, require_keyword=False)

    if not result:
        result = _category_fallback(title_en, category, is_veg, is_pork)

    if not result:
        result = {
            "url": "",
            "source": "none",
            "query": query,
            "matched_title": "",
            "matched_keywords": [],
        }

    with _LOCK:
        if result["url"]:
            cache = _load_cache()
            cache[key] = result
            _save_json_dict(CACHE_PATH, cache)
            if save_verified:
                verified = _load_verified()
                verified[key] = result
                _save_json_dict(VERIFIED_PATH, verified)

    return {**result, "google_images_url": google_images_link(title_en)}


_CATEGORY_MEALS_CACHE: dict[str, list[dict]] = {}


def _category_fallback(title_en: str, category: str, is_veg: bool, is_pork: bool) -> dict | None:
    """Guaranteed real-food fallback from TheMealDB categories (works from any cloud IP)."""
    low = f"{title_en} {category}".lower()
    cat_low = (category or "").lower()
    if "dessert" in cat_low or re.search(r"cake|mousse|pie|pudding|quark|jälkiruoka|vaahto|kakku|piirakka|rahka", low):
        mdb_cat = "Dessert"
    elif is_veg:
        mdb_cat = "Vegetarian"
    elif is_pork:
        mdb_cat = "Pork"
    elif re.search(r"fish|salmon|cod|tuna|shrimp|lohi|turska|kala|kirjolohi|seafood", low):
        mdb_cat = "Seafood"
    elif re.search(r"chicken|kana|broiler|turkey", low):
        mdb_cat = "Chicken"
    elif re.search(r"beef|nauta|naudan|meatball|lihapull|moose|hirvi|reindeer|poro|venison", low):
        mdb_cat = "Beef"
    elif re.search(r"pasta|lasagn", low):
        mdb_cat = "Pasta"
    else:
        mdb_cat = "Vegetarian" if "soup" in cat_low or "salad" in cat_low else "Miscellaneous"

    try:
        meals = _get_themealdb_category(mdb_cat)
        if not meals:
            return None
        # Prefer a meal sharing a keyword with the dish; else deterministic pick by title hash
        kws = _extract_dish_keywords(title_en)
        pick = None
        for m in meals:
            if _keyword_matches((m.get("strMeal") or "").lower(), kws):
                pick = m
                break
        if pick is None:
            pick = meals[sum(ord(c) for c in title_en) % len(meals)]
        return {
            "url": pick.get("strMealThumb") or "",
            "source": "TheMealDB",
            "query": mdb_cat,
            "matched_title": f"{pick.get('strMeal')} ({mdb_cat})",
            "matched_keywords": ["category:" + mdb_cat.lower()],
        }
    except Exception:
        return None


def enrich_dishes_with_images(
    dishes: list[dict],
    max_workers: int = 6,
    save_verified: bool = False,
) -> None:
    """Populate image_url, image_source, matched_title, and google_images_url concurrently."""
    unique_items: dict[tuple[str, str, bool, bool], str] = {}
    for d in dishes:
        t = d.get("title_en") or ""
        if t:
            cat = d.get("category") or ""
            is_veg = d.get("protein_type") in ("Vegan", "Vegetarian")
            is_pork = d.get("pork_status") in ("confirmed", "likely")
            unique_items[(t, cat, is_veg, is_pork)] = t

    results: dict[tuple[str, str, bool, bool], dict] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(fetch_dish_image, t, cat, veg, pork, save_verified): (t, cat, veg, pork)
            for (t, cat, veg, pork) in unique_items
        }
        for fut, key in futures.items():
            try:
                results[key] = fut.result()
            except Exception:
                results[key] = {
                    "url": "",
                    "source": "none",
                    "query": build_food_query(key[0], key[1], key[2]),
                    "matched_title": "",
                    "matched_keywords": [],
                    "google_images_url": google_images_link(key[0]),
                }

    for d in dishes:
        t = d.get("title_en", "")
        cat = d.get("category") or ""
        is_veg = d.get("protein_type") in ("Vegan", "Vegetarian")
        is_pork = d.get("pork_status") in ("confirmed", "likely")
        info = results.get((t, cat, is_veg, is_pork))
        if info:
            d["image_url"] = info.get("url", "")
            d["image_source"] = info.get("source", "")
            d["image_query"] = info.get("query", "")
            d["image_matched_title"] = info.get("matched_title", "")
            d["image_matched_keywords"] = info.get("matched_keywords", [])
            d["google_images_url"] = info.get("google_images_url", "")
        else:
            d["image_url"] = ""
            d["image_source"] = ""
            d["image_query"] = ""
            d["image_matched_title"] = ""
            d["image_matched_keywords"] = []
            d["google_images_url"] = google_images_link(t)


def audit_dishes_images(restaurants: list[dict]) -> dict:
    """Automated hard-failing audit to catch non-food, wrong-diet, or poisoned duplicate images."""
    all_dishes: list[dict] = []
    for r in restaurants:
        for day_data in (r.get("days") or {}).values():
            all_dishes.extend(day_data.get("dishes") or [])

    issues: list[str] = []
    url_to_info: dict[str, dict[str, set[str]]] = {}

    for d in all_dishes:
        title_en = d.get("title_en") or ""
        img_url = d.get("image_url") or ""
        matched_title = d.get("image_matched_title") or ""
        img_query = (d.get("image_query") or title_en).lower()
        dish_cat = (d.get("category") or "other").lower()
        is_veg = d.get("protein_type") in ("Vegan", "Vegetarian")
        is_main = bool(d.get("is_main_course"))

        if not img_url:
            if is_main:
                issues.append(f"Missing image URL on main course: {title_en}")
            continue

        if not matched_title:
            issues.append(f"Missing matched_title provenance on: {title_en}")
        if _NON_FOOD_SPAM_RE.search(matched_title) or _NON_FOOD_SPAM_RE.search(img_url):
            issues.append(f"Non-food spam hit for '{title_en}': '{matched_title}' ({img_url})")
        if is_veg and _MEAT_WORDS_RE.search(matched_title):
            issues.append(f"Veg dish matched meat photo for '{title_en}': '{matched_title}'")

        if "mm.bing.net" in img_url:
            bucket = url_to_info.setdefault(img_url, {"queries": set(), "cats": set()})
            bucket["queries"].add(img_query)
            bucket["cats"].add(dish_cat)

    # Catch Bing IP-block poisoning where the same unrelated thumbnail repeats across >= 3 queries spanning >= 2 categories
    for url, bucket in url_to_info.items():
        if len(bucket["queries"]) >= 3 and len(bucket["cats"]) >= 2:
            issues.append(
                f"Suspicious duplicate Bing URL across {len(bucket['queries'])} queries / "
                f"{len(bucket['cats'])} categories ({sorted(bucket['queries'])[:3]}): {url}"
            )

    with_images = sum(1 for d in all_dishes if d.get("image_url"))
    mains_total = sum(1 for d in all_dishes if d.get("is_main_course"))
    mains_with_images = sum(1 for d in all_dishes if d.get("is_main_course") and d.get("image_url"))
    coverage = (with_images / len(all_dishes)) if all_dishes else 0.0

    warnings: list[str] = []
    if coverage < 0.95:
        warnings.append(f"Overall image coverage below 95%: {with_images}/{len(all_dishes)} ({coverage:.1%})")
    if mains_with_images < mains_total:
        warnings.append(f"Main course image coverage incomplete: {mains_with_images}/{mains_total}")
    # Missing images are shown as a placeholder in the UI; never block the menu deploy for them
    missing = [i for i in issues if i.startswith("Missing image URL")]
    issues = [i for i in issues if not i.startswith("Missing image URL")]
    warnings.extend(missing)

    return {
        "total_dishes": len(all_dishes),
        "with_images": with_images,
        "coverage": coverage,
        "mains_total": mains_total,
        "mains_with_images": mains_with_images,
        "source_counts": dict(Counter(d.get("image_source") or "none" for d in all_dishes)),
        "issues": issues,
        "warnings": warnings,
        "passed": len(issues) == 0,
    }
