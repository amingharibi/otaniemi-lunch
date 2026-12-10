"""Finnish-first food photograph fetcher (Finnish recipe sites + Finnish Bing) and image auditor."""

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

try:
    from ai_image_evaluator import evaluate_candidates_with_ai, is_ai_evaluator_available
except Exception:  # pragma: no cover - lightweight CI fallback
    def is_ai_evaluator_available() -> bool:
        return False

    def evaluate_candidates_with_ai(candidates: list[dict], **_: object) -> list[dict]:
        return candidates

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, "cache")
CACHE_PATH = os.path.join(CACHE_DIR, "images_cache.json")
VERIFIED_PATH = os.path.join(BASE_DIR, "verified_images.json")

_LOCK = threading.Lock()
_MDB_LOCK = threading.Lock()
_WP_LOCK = threading.Lock()
_SITE_SEM = threading.Semaphore(10)
_BING_SEM = threading.Semaphore(2)
_BING_CONSEC_FAILS = 0
_BING_DISABLED = os.environ.get("DISABLE_BING", "0") in ("1", "true", "yes")
_CACHE: dict[str, dict] | None = None
_VERIFIED: dict[str, dict] | None = None
_WP_QUERY_CACHE: dict[tuple[str, str], list[dict]] = {}
_CATEGORY_MEALS_CACHE: dict[str, list[dict]] = {}

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "fi-FI,fi;q=0.9,en;q=0.8",
}

_WATERMARK_DOMAINS_RE = re.compile(
    r"(?:shutterstock|istockphoto|alamy|123rf|dreamstime|vecteezy|depositphotos|"
    r"gettyimages|stock\.adobe|bigstock|canstock|freepik|deviantart|pixiv|artstation|"
    r"ebay|amazon|aliexpress|etsy|redbubble|teespring|fandom\.com|wikia|steam|playstation|xbox|nintendo|"
    r"wikipedia\.org|wikimedia\.org)",
    re.IGNORECASE,
)

_NON_FOOD_SPAM_RE = re.compile(
    r"\b(?:"
    r"ps5|ps4|playstation|xbox|nintendo|switch|anime|manga|chibi|vtuber|"
    r"wallpaper|avatar|meme|shirt|t-shirt|hoodie|merch|toy|plush|figurine|"
    r"minecraft|roblox|fortnite|pokemon|pikachu|genshin|nft|crypto|"
    r"iphone|samsung|laptop|movie|netflix|spotify|album|lyrics|cosplay|fanart|"
    r"areena|televisio|elokuva|hiusmalli|kampaus|"
    r"kotiliesi19\d\d|kristaylinen|illallinen|juhannusmenu|pääsiäismenu|"
    r"päiväretk\w*|talviretki|retkiruok\w*|kokkikoulu|\bkirja\b|julkaistu|virtuaalinen|\bkutsut\b|arkisto|nostalgia|"
    r"raw|uncooked|package|packaging|supermarket|grocery|nutrition\s+label|"
    r"infographic|chart|clipart|vector|cartoon|drawing|illustration|logo|icon|"
    r"menu\s+template|book\s+cover|poster|diagram|flag|map|coat\s+of\s+arms|svg"
    r")\b",
    re.IGNORECASE,
)

_MEAT_WORDS_RE = re.compile(
    r"\b(?:"
    r"pork|bacon|ham|chorizo|salami|sausage|beef|steak|chicken|turkey|duck|"
    r"eel|fish|salmon|tuna|shrimp|prawn|meat|meatball|meatballs|lamb|prosciutto|pepperoni|veal|mutton|"
    r"possu\w*|porsaa\w*|porsas\w*|kinkku\w*|pekoni\w*|nauta\w*|naudan\w*|"
    r"broiler\w*|kana(?!nmun)\w*|kalkkuna\w*|lohi\w*|lohta|kirjoloh\w*|silak\w*|turska\w*|"
    r"kala\w*|hauki\w*|kuha\w*|ahven\w*|muik\w*|kampela\w*|sardiin\w*|anjovis\w*|sill\w*|makrill\w*|tonnikal\w*|liha\w*|hirvi\w*|poro\w*|riista\w*|karitsa\w*|lammas\w*|ankka\w*|makkara\w*|nakki\w*|katkarapu\w*"
    r")\b",
    re.IGNORECASE,
)

_PORK_WORDS_RE = re.compile(
    r"\b(?:"
    r"pork|bacon|ham|chorizo|prosciutto|pancetta|salami|pepperoni|gammon|lard|"
    r"possu\w*|porsaa\w*|porsas\w*|sianliha\w*|pekoni\w*|kinkku\w*|savupotk\w*"
    r")\b",
    re.IGNORECASE,
)

_FINNISH_FOOD_DOMAINS = (
    "kotiliesi.fi",
    "martat.fi",
    "kotikokki.net",
    "valio.fi",
    "k-ruoka.fi",
    "yhteishyva.fi",
    "meillakotona.fi",
    "hellapoliisi.fi",
    "kinuskikissa.fi",
    "soppa365.fi",
    "ruoka.fi",
    "viimeistamuruamyoten.com",
    "arla.fi",
    "anna.fi",
)

_FI_STOPWORDS = {
    "ja", "tai", "sekä", "kera", "kanssa", "ilman", "sis", "cont", "nuts",
    "paistettua", "paistettu", "paistettuja", "paistetut", "keitettyä", "keitetty",
    "höyrytettyä", "rapeaa", "rapeat", "rapeaksi", "kermaista", "kermainen",
    "täyteläinen", "tuoreilla", "tuoreella", "tuoreita", "tuore", "tuoreet",
    "luomu", "luomua", "talon", "mummon", "perinteinen", "perinteistä",
    "maustettu", "maustettua", "maustetut", "glaseerattuja", "glaseerattu",
    "paahdettua", "paahdetut", "paahdettu", "kuorrutettua", "haudutettua",
    "maukas", "maukasta", "maukkaan", "tulista", "samettinen", "itse", "tehdyt",
    "pikku", "pieni", "pöydän", "from", "the", "bowl", "with", "and",
    "klo", "annos", "kpl", "filee", "veg", "vegaani", "vegaanista", "vegaaninen",
    "vegaanisia", "kasvis", "sopii", "sopiva", "opiskelijan", "ruispaneroidut",
    "jouluinen", "joulun", "täytetyt", "täytetty", "juhla",
    "factoryn", "tomaattista", "rukiiset", "puolukkahillo", "kermainen",
    "maukasta", "rapeaa", "rapeaksi", "ranskalaisia", "ranskalaiset",
    "sitruunavinaigretellä", "kai", "yang", "prik", "thai", "dum",
    "aasialaisittain", "intialaisella", "kreikkalaisittain", "beyond", "meat",
    "kastikkeessa", "kastike", "kastiketta", "nepalilainen", "afrikkalaista",
    "intialainen", "kreikkalainen", "aasialainen", "kiinalainen", "italialainen",
    "marokkolainen", "espanjalainen", "sinappikastike", "sinappi", "viski",
}

_FI_SEARCH_SYNONYMS: dict[str, str] = {
    "saksanhirvikäristystä": "hirvikäristys",
    "saksanhirvikäristys": "hirvikäristys",
    "kinkkulasagnette": "lasagnette",
    "jauhelihalasagnette": "lasagnette",
    "broilerilasagnette": "lasagnette",
    "sinappikinkkua": "joulukinkku",
    "sinappikinkku": "joulukinkku",
    "nyhtöpossua": "nyhtöpossuburgeri nyhtöpossu",
    "chorizopastavuokaa": "chorizopasta",
    "tomaattimoussakaa": "moussaka",
    "moussakaa": "moussaka",
    "silli": "sillisalaatti",
    "sinappisilli": "silli",
    "kuhaa": "kuha",
    "turskaa": "uunilohi",
    "herkkusieni-tofupata": "tofupata",
    "herkkusieni": "sienipata",
    "silakkapihvit": "silakkapihvit",
    "silakkapihvejä": "silakkapihvit",
    "lohimurekepihvit": "lohipihvit",
    "kananlehtipihvejä": "kanafilee",
    "kanan": "kana",
    "lehtipihvejä": "lehtipihvi",
    "kanafilee": "kanafilee",
    "naudanlihaa": "naudanliha",
    "naudan": "naudanliha",
    "parsakaalia": "parsakaali",
    "paneroitua": "paneroitu",
    "jauhelihamureketta": "lihamureke",
    "jauhelihapihvit": "jauhelihapihvit",
    "jauhelihapihvejä": "jauhelihapihvit",
    "lihapullia": "lihapyörykät",
    "lihapullat": "lihapyörykät",
    "lihapyörykät": "lihapyörykät",
    "naudanlihapullia": "lihapyörykät",
    "porsaanleikettä": "porsaanleike",
    "porsaanleike": "porsaanleike",
    "hernekeitto": "hernekeitto",
    "hernekeittoa": "hernekeitto",
    "kalakeitto": "kalakeitto",
    "kalakeittoa": "kalakeitto",
    "lohikeittoa": "lohikeitto",
    "mustajuurikeitto": "palsternakkasosekeitto",
    "palsternakkasosekeitto": "palsternakkasosekeitto",
    "porkkanasosekeitto": "porkkanasosekeitto",
    "porkkana-rakuunasosekeittoa": "porkkanasosekeitto",
    "bataattisosekeitto": "bataattisosekeitto",
    "purjo-perunasosekeitto": "purjo-perunasosekeitto",
    "sitruunariisiä": "sitruunariisi",
    "herkkusieni-tofupata": "herkkusieni tofu",
    "porkkanalaatikkoa": "porkkanalaatikko",
    "lanttulaatikkoa": "lanttulaatikko",
    "perunalaatikkoa": "perunalaatikko",
    "joulutorttuja": "joulutorttu",
    "pipareita": "piparkakut",
    "rosollia": "rosolli",
    "salmiakkivaahtoa": "salmiakkimousse",
    "pannukakku": "pannukakku",
    "letut": "letut",
    "pinaattiohukaiset": "pinaattiletut",
    "juustokakku": "juustokakku",
    "kakkupalalajitelma": "täytekakku",
    "jälkiruoka": "jälkiruoka",
    "jäätelöbaari": "jäätelö",
    "pyttipannua": "pyttipannu",
    "pyttipannu": "pyttipannu",
    "kaalikääryleitä": "kaalikääryleet",
    "kasviskaalikääryleitä": "kaalikääryleet",
    "kasviskaaliikääryleitä": "kaalikääryleet",
    "soijapyöryköitä": "kasvispyörykät",
    "bataatti-munakoisopataa": "munakoiso",
    "munakoisopataa": "munakoiso",
    "bataatti-papupataa": "papupata",
    "papupataa": "papupata",
    "kasvispihvit": "kasvispihvit",
    "juures-kasvispihvit": "kasvispihvit",
    "kasvispihvejä": "kasvispihvit",
    "härkistä": "härkis",
    "mifua": "mifu",
    "quornia": "quorn",
    "falafelejä": "falafel",
    "bolognesea": "bolognese",
    "caesar": "caesar-salaatti",
    "katkarapu-sitruunarisottoa": "katkarapurisotto",
    "sillikaviaari": "silli",
    "sillisalaatti": "sillisalaatti",
    "graavilohiviettelys": "graavilohi",
    "kylmäsavulohi-perunasalaatti": "savulohisalaatti",
    "maksapasteija": "maksapasteija",
    "kalkkunaleikkele": "kalkkuna",
    "juustolajitelma": "juustotarjotin",
    "metsäsienilasagnea": "sienilasagne",
    "metsäsienilasagne": "sienilasagne",
    "kinkkupastaa": "kinkkupasta",
    "kinkkupasta": "kinkkupasta",
    "kananmunanpuolikkaat": "viiriäisenmunat munat",
    "kananmunanpuolikkaita": "viiriäisenmunat munat",
    "glögiä": "glögi",
    "glögi": "glögi",
    "hot": "hodari",
    "dogeja": "hodari",
    "subway": "patonki",
    "muikut": "paistetut muikut",
    "uunimakkaraa": "uunimakkara",
    "hampurilais": "burgeri",
    "burgereita": "burgeri",
    "kasvisburgereita": "kasvisburgeri",
    "naudanlihaburgereita": "hampurilainen",
    "bao": "bao buns",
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


def _clean_finnish_text(title_fi: str, title_en: str = "") -> str:
    raw = (title_fi or title_en or "").strip()
    raw = re.sub(r"\([^)]*\)", " ", raw)
    # Strip standalone uppercase Finnish diet codes (never inside words like Mifua or Leivät)
    raw = re.sub(r"(?<!\S)(?:VEG|Veg|VL|VS|KA|KO|SO|PA|PÄ|SE|G|L|M|K|VE)(?:/(?:G|L|M|VE|K))*\*?(?=\s|$|,)", " ", raw)
    raw = re.sub(r"[^A-Za-zÅÄÖåäö0-9\s-]", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw


def _extract_fi_keywords_ranked(title_fi: str, title_en: str = "") -> tuple[list[str], list[str]]:
    """Extract Finnish keywords, separating canonical dish synonyms so they lead queries."""
    clean = _clean_finnish_text(title_fi, title_en).lower()
    words: list[str] = []
    priority: list[str] = []
    for raw_w in clean.split():
        w = raw_w.strip("-")
        if len(w) <= 2 or w in _FI_STOPWORDS:
            continue
        if w in _FI_SEARCH_SYNONYMS:
            mapped = _FI_SEARCH_SYNONYMS[w]
            for part in mapped.split():
                if len(part) > 2:
                    if part not in words:
                        words.append(part)
                    if part not in priority:
                        priority.append(part)
            continue
        sub_tokens = [s for s in w.split("-") if len(s) > 2 and s not in _FI_STOPWORDS] if "-" in w else [w]
        for sub in sub_tokens:
            if sub in _FI_SEARCH_SYNONYMS:
                mapped = _FI_SEARCH_SYNONYMS[sub]
                for part in mapped.split():
                    if len(part) > 2:
                        if part not in words:
                            words.append(part)
                        if part not in priority:
                            priority.append(part)
            elif sub not in words:
                words.append(sub)
    return words, priority


def _extract_fi_keywords(title_fi: str, title_en: str = "") -> list[str]:
    words, _ = _extract_fi_keywords_ranked(title_fi, title_en)
    return words


def build_food_query(title_en: str, category: str = "", is_veg: bool = False, title_fi: str = "") -> str:
    """Build a Finnish culinary image query from the dish's Finnish name."""
    kws = _extract_fi_keywords(title_fi, title_en)
    if kws:
        # Prioritize strong dish nouns (often longer or mapped synonym words)
        core = " ".join(kws[:4])
        if is_veg and not any(v in core for v in ("kasvis", "vege", "vegaani", "tofu", "linssi", "papu", "härkis", "falafel")):
            return f"kasvis {core} resepti"
        return f"{core} resepti"
    clean_en = re.sub(r"\([^)]*\)", " ", title_en or "").strip()
    return f"{clean_en} ruoka" if clean_en else "lounas ruoka"


def google_images_link(title_en: str, title_fi: str = "") -> str:
    q = build_food_query(title_en, title_fi=title_fi)
    return "https://www.google.com/search?tbm=isch&q=" + urllib.parse.quote(q)


def _normalize_img_url(url: str) -> str:
    """Percent-encode any non-ASCII characters in URL path/query for HTTP clients."""
    if not url or url.isascii():
        return url
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(urllib.parse.unquote(parts.query), safe="=&:@!$'()*+,;/-._~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def _fi_stem_matches(text_low: str, kws: list[str]) -> list[str]:
    """Match Finnish words by root stem (first 5-6 chars) so inflections match cleanly."""
    matched: list[str] = []
    for kw in kws:
        stem = kw[:6] if len(kw) >= 7 else (kw[:5] if len(kw) >= 5 else kw)
        if stem in text_low or kw in text_low:
            matched.append(kw)
    return matched


def _fetch_wp_raw(endpoint: str, query: str) -> list[dict]:
    cache_key = (endpoint, query.lower())
    with _WP_LOCK:
        if cache_key in _WP_QUERY_CACHE:
            return _WP_QUERY_CACHE[cache_key]
    url = f"{endpoint}?search={urllib.parse.quote(query)}&orderby=relevance&_embed=wp:featuredmedia&per_page=8"
    for attempt in range(2):
        try:
            with _SITE_SEM:
                req = urllib.request.Request(url, headers=_HEADERS)
                with urllib.request.urlopen(req, timeout=6) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            out = data if isinstance(data, list) else []
            with _WP_LOCK:
                _WP_QUERY_CACHE[cache_key] = out
            return out
        except Exception:
            if attempt == 0:
                time.sleep(0.3)
    return []


def _wp_search_site(
    site_name: str,
    endpoint: str,
    query: str,
    kws: list[str],
    is_veg: bool,
    is_pork: bool,
    title_fi: str = "",
) -> list[tuple[float, dict]]:
    try:
        data = _fetch_wp_raw(endpoint, query)
        if not data:
            return []

        dish_low = (title_fi or "").lower()
        hits: list[tuple[float, dict]] = []
        seen_urls: set[str] = set()
        for item in data:
            title = html.unescape(re.sub(r"<[^>]+>", "", ((item.get("title") or {}).get("rendered") or ""))).strip()
            if not title or _NON_FOOD_SPAM_RE.search(title):
                continue
            emb = ((item.get("_embedded") or {}).get("wp:featuredmedia") or [{}])[0]
            sizes = (emb.get("media_details") or {}).get("sizes") or {}
            img_url = _normalize_img_url(
                (sizes.get("medium_large") or sizes.get("large") or sizes.get("medium") or {}).get("source_url")
                or emb.get("source_url")
                or ""
            )
            if not img_url or not img_url.startswith("http") or img_url in seen_urls:
                continue
            alt_text = (emb.get("alt_text") or "").strip()
            if _NON_FOOD_SPAM_RE.search(f"{title} {img_url} {alt_text}"):
                continue
            if "/uploads/reseptit/" in img_url and not alt_text:
                continue

            if is_veg and _MEAT_WORDS_RE.search(title):
                continue
            if not is_pork and _PORK_WORDS_RE.search(title):
                continue

            title_low = title.lower()
            if re.search(r"\b(?:chai|tee|teetä|cashewkerma|mausteseos|cookbook)\b", title_low) and not re.search(r"\b(?:chai|tea|tee|drink|glögi)\b", dish_low):
                continue
            if re.search(r"\bsardiin\w*|\blevite\b|\btofulevite\b|\bpikkeli\w*", title_low):
                continue
            if re.search(r"\b(?:joulutorttu|joulutortut)\b", title_low) and not re.search(r"torttu|pastry|pastries|pipar", dish_low):
                continue
            if ("keitto" in dish_low or "sosekeitto" in dish_low) and re.search(r"leipä|sämpylä|piirak|kakku|bruschet", title_low):
                continue
            if "riisi" in dish_low and re.search(r"\b(?:gyros|kebab)\b", title_low) and not re.search(r"gyros|kebab", dish_low):
                continue

            matched = _fi_stem_matches(title_low, kws)
            if not matched:
                continue

            sc = len(matched) * 5.0
            if title_low == query.lower() or any(title_low == kw for kw in kws):
                sc += 8.0
            elif query.lower()[:6] in title_low:
                sc += 3.0
            if "/uploads/202" in img_url:
                sc += 2.0
            elif "/uploads/reseptit/" in img_url:
                sc -= 2.0
            if not is_veg and re.search(r"\b(?:tofu\w*|vegaan\w*|kasvis\w*|kauraa?\b|härkis\w*|nyhtökaur\w*)\b", title_low):
                sc -= 10.0
            if any(w in dish_low for w in ("beef", "nauta", "chicken", "kana", "broiler")) and re.search(r"parsakaali\s+uunissa|uunikasvikset|uunijuurekset", title_low):
                sc -= 12.0
            if "kik" in title_low and "kik" not in dish_low:
                sc -= 8.0
            if not any(w in dish_low for w in ("kana", "broiler", "chicken")) and re.search(r"\b(?:kana|broiler|chicken|turkey|kalkkuna)\w*", title_low):
                sc -= 10.0
            if any(w in dish_low for w in ("kana", "broiler", "chicken", "beef", "nauta")) and re.search(r"\b(?:lohi|lohta|kirjolohi|sardiini|kala)\w*", title_low):
                sc -= 10.0
            if any(w in dish_low for w in ("fish", "kala", "lohi", "turska", "white fish")) and re.search(r"\b(?:chicken|kana|broiler|pork|beef|meatball)\w*", title_low):
                sc -= 12.0
            if re.search(r"piirak|torttu|muffini|kakku|bruschet|voileip", title_low) and not re.search(r"piirak|torttu|muffini|kakku|bruschet|leip", dish_low):
                sc -= 5.0
            if "pasta" in title_low and not re.search(r"pasta|lasagn|nuudel|spaget", dish_low):
                sc -= 4.0
            if "salaat" in title_low and not re.search(r"salaat|rosoll", dish_low):
                sc -= 6.0
            if "kääryle" in title_low and "kääryle" not in dish_low:
                sc -= 5.0

            seen_urls.add(img_url)
            hits.append((
                sc,
                {
                    "url": img_url,
                    "source": site_name,
                    "query": query,
                    "matched_title": title[:140],
                    "matched_keywords": matched,
                    "_text_score": round(sc, 2),
                },
            ))
        hits.sort(key=lambda x: x[0], reverse=True)
        return hits
    except Exception:
        return []


def _merge_scored_candidates(hits: list[tuple[float, dict]], limit: int = 5) -> dict | None:
    if not hits:
        return None
    hits_sorted = sorted(hits, key=lambda x: x[0], reverse=True)
    cands: list[dict] = []
    seen_urls: set[str] = set()
    for _, cand in hits_sorted:
        u = cand.get("url") or ""
        if u and u not in seen_urls:
            seen_urls.add(u)
            cands.append(cand)
        if len(cands) >= limit:
            break
    if not cands:
        return None
    top = dict(cands[0])
    top["candidates"] = cands
    return top


_EN_STOPWORDS = {
    "with", "and", "in", "on", "of", "the", "for", "by", "from", "to", "sauce",
    "rice", "basmati", "jasmine", "mashed", "potatoes", "roasted", "steamed",
    "crispy", "creamy", "fresh", "spicy", "sweet", "traditional", "homemade",
    "home", "made", "style", "organic", "house", "daily", "special", "served",
    "flavorful", "rich", "glaze", "glazed", "sauce", "yoghurt", "yogurt",
    "mayonnaise", "fries", "wedges", "salad", "vegan", "vegetarian", "nuts",
    "cont", "gravy", "vegetables", "boiled", "dip", "oil", "spread",
}


def _extract_en_queries(title_en: str) -> list[str]:
    clean = re.sub(r"\([^)]*\)", " ", title_en or "")
    clean = re.sub(r"\b(?:G|L|M|VL|VE|VEG|VS|KA|KO|SO|PA|PÄ|SE|CONT\.?\s*NUTS)\b", " ", clean)
    core = re.split(r"\b(?:with|&|in\s+creamy|in\s+traditional|in\s+rich|in\s+spicy)\b|,", clean, maxsplit=1, flags=re.IGNORECASE)[0]
    core_low = core.lower()
    if "white fish" in core_low or "fried fish" in core_low:
        return ["crispy fried fish", "fish and chips"]
    if "vegetable wok" in core_low or "soy vegetable wok" in core_low:
        return ["vegetable stir fry", "tofu stir fry"]
    if "christmas lunch" in core_low:
        return ["roast ham", "christmas dinner"]
    if "beef minced meat balls" in core_low or "meat balls" in core_low:
        return ["greek meatballs", "meatballs"]
    if "mushroom and tofu" in core_low:
        return ["mushroom tofu stew", "tofu stew"]
    core_words = [w.strip("-,.*'\"") for w in core_low.split()]
    kws = [w for w in core_words if len(w) > 2 and w not in _EN_STOPWORDS]
    if not kws:
        all_words = [w.strip("-,.*'\"") for w in clean.lower().split()]
        kws = [w for w in all_words if len(w) > 2 and w not in _EN_STOPWORDS]
    queries: list[str] = []
    if len(kws) >= 2:
        queries.append(" ".join(kws[:3]))
        queries.append(" ".join(kws[:2]))
    elif kws:
        queries.append(kws[0])
    return queries[:2]


def _search_en_culinary_sites(
    title_en: str,
    category: str,
    is_veg: bool,
    is_pork: bool,
) -> list[dict]:
    """Search clean international culinary WP recipe APIs using official English dish names."""
    queries = _extract_en_queries(title_en)
    if not queries:
        return []
    dish_low = (title_en or "").lower()
    cat_low = (category or "").lower()
    is_asian = any(w in dish_low for w in ("teriyaki", "wok", "soy", "sesame", "bao", "cashew", "broccoli", "curry", "tikka", "butter chicken", "kai yang", "thai"))
    is_fish_en = any(w in dish_low for w in ("fish", "salmon", "cod", "trout", "herring", "vendace"))
    if is_veg:
        sites = [
            ("MinimalistBaker", "https://minimalistbaker.com/wp-json/wp/v2/posts"),
            ("WoksOfLife", "https://thewoksoflife.com/wp-json/wp/v2/posts"),
            ("RecipeTinEats", "https://www.recipetineats.com/wp-json/wp/v2/posts"),
        ]
    elif is_fish_en:
        sites = [
            ("OnceUponAChef", "https://www.onceuponachef.com/wp-json/wp/v2/posts"),
            ("RecipeTinEats", "https://www.recipetineats.com/wp-json/wp/v2/posts"),
            ("SpendWithPennies", "https://www.spendwithpennies.com/wp-json/wp/v2/posts"),
        ]
    elif is_asian:
        sites = [
            ("RecipeTinEats", "https://www.recipetineats.com/wp-json/wp/v2/posts"),
            ("WoksOfLife", "https://thewoksoflife.com/wp-json/wp/v2/posts"),
            ("CafeDelites", "https://cafedelites.com/wp-json/wp/v2/posts"),
        ]
    else:
        sites = [
            ("RecipeTinEats", "https://www.recipetineats.com/wp-json/wp/v2/posts"),
            ("OnceUponAChef", "https://www.onceuponachef.com/wp-json/wp/v2/posts"),
            ("SpendWithPennies", "https://www.spendwithpennies.com/wp-json/wp/v2/posts"),
            ("NatashasKitchen", "https://natashaskitchen.com/wp-json/wp/v2/posts"),
            ("Skinnytaste", "https://www.skinnytaste.com/wp-json/wp/v2/posts"),
        ]

    kws = [w for w in queries[0].split() if len(w) > 2]
    all_hits: list[tuple[float, dict]] = []
    for q in queries:
        for sname, surl in sites:
            site_hits = _wp_search_site(sname, surl, q, kws, is_veg=is_veg, is_pork=is_pork, title_fi=title_en)
            if site_hits:
                all_hits.extend(site_hits)
        if len(all_hits) >= 4:
            break
    merged = _merge_scored_candidates(all_hits, limit=6)
    return merged.get("candidates", []) if merged else []


def _search_finnish_sites(
    title_fi: str,
    title_en: str,
    category: str,
    is_veg: bool,
    is_pork: bool,
) -> dict | None:
    """Search authentic Finnish recipe websites using Finnish dish keywords."""
    kws, priority_kws = _extract_fi_keywords_ranked(title_fi, title_en)
    if not kws:
        return None

    cat_low = (category or "").lower()
    is_dessert = "dessert" in cat_low or any(
        w in (title_fi + " " + title_en).lower()
        for w in ("kakku", "piirakka", "rahka", "torttu", "vaahto", "mousse", "lettu", "pannukak", "pulla", "cake", "pie")
    )

    # Order sites by specialty for fastest, most accurate Finnish matches
    if is_dessert:
        sites = [
            ("Kinuskikissa.fi", "https://www.kinuskikissa.fi/wp-json/wp/v2/posts"),
            ("Kotiliesi.fi", "https://kotiliesi.fi/wp-json/wp/v2/resepti"),
        ]
    elif is_veg:
        sites = [
            ("Kotiliesi.fi", "https://kotiliesi.fi/wp-json/wp/v2/resepti"),
            ("Martat.fi", "https://www.martat.fi/wp-json/wp/v2/recipe"),
            ("Viimeistämuruamyöten", "https://viimeistamuruamyoten.com/wp-json/wp/v2/posts"),
        ]
    else:
        sites = [
            ("Kotiliesi.fi", "https://kotiliesi.fi/wp-json/wp/v2/resepti"),
            ("Martat.fi", "https://www.martat.fi/wp-json/wp/v2/recipe"),
        ]

    # Candidate Finnish search queries: synonym nouns first, then 2-word core phrase, then longest nouns
    queries: list[str] = []
    if "kana" in kws and "lehtipihvi" in kws:
        queries.append("kanafilee")
        if "kanafilee" not in kws:
            kws.append("kanafilee")
    if len(priority_kws) >= 2:
        queries.append(" ".join(priority_kws[:2]))
    for pw in priority_kws[:2]:
        if pw not in queries:
            queries.append(pw)
    if len(kws) >= 2:
        q2 = " ".join(kws[:2])
        if q2 not in queries:
            queries.append(q2)
    if kws and kws[0] not in queries:
        queries.append(kws[0])
    for w in sorted(kws, key=len, reverse=True)[:2]:
        if w not in queries:
            queries.append(w)

    all_hits: list[tuple[float, dict]] = []
    for q in queries[:3]:
        for sname, surl in sites:
            site_hits = _wp_search_site(sname, surl, q, kws, is_veg=is_veg, is_pork=is_pork, title_fi=title_fi)
            if site_hits:
                all_hits.extend(site_hits)
        if all_hits and max(h[0] for h in all_hits) >= 13.0 and len({h[1]["url"] for h in all_hits}) >= 3:
            break
    return _merge_scored_candidates(all_hits, limit=6)


def _search_bing_finnish(
    query: str,
    kws: list[str],
    is_veg: bool = False,
    is_pork: bool = False,
) -> dict | None:
    """Search Bing Images with Finnish food query, preferring Finnish domains (.fi)."""
    global _BING_CONSEC_FAILS, _BING_DISABLED
    if _BING_DISABLED or not kws:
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
            time.sleep(0.2)
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=5) as resp:
                page_html = resp.read().decode("utf-8", "ignore")

        raw_matches = re.findall(r'm="(\{[^"]*turl[^"]*\})"', page_html)
        if not raw_matches:
            with _LOCK:
                _BING_CONSEC_FAILS += 1
                if _BING_CONSEC_FAILS >= 5:
                    _BING_DISABLED = True
            return None

        with _LOCK:
            _BING_CONSEC_FAILS = 0

        best: tuple[float, dict, list[str], str] | None = None
        for idx, raw in enumerate(raw_matches[:12]):
            try:
                obj = json.loads(html.unescape(raw))
            except Exception:
                continue
            title = (obj.get("t") or "").strip()
            turl = (obj.get("turl") or "").strip()
            murl = (obj.get("murl") or "").strip()
            purl = (obj.get("purl") or "").strip()

            if not turl.startswith("http"):
                continue
            combined_urls = f"{turl} {murl} {purl}"
            if _WATERMARK_DOMAINS_RE.search(combined_urls):
                continue
            if _NON_FOOD_SPAM_RE.search(title) or _NON_FOOD_SPAM_RE.search(combined_urls):
                continue
            if is_veg and (_MEAT_WORDS_RE.search(title) or _MEAT_WORDS_RE.search(combined_urls)):
                continue
            if not is_pork and (_PORK_WORDS_RE.search(title) or _PORK_WORDS_RE.search(combined_urls)):
                continue

            matched = _fi_stem_matches(f"{title} {purl}".lower(), kws)
            if not matched:
                continue

            is_fi_site = any(dom in purl.lower() for dom in _FINNISH_FOOD_DOMAINS) or ".fi/" in purl.lower()
            has_recipe_signal = bool(re.search(r"resepti|ruoka|keittiö|kotikokki|valio|k-ruoka|kotiliesi|martat|recipe|food", f"{title} {purl}", re.I))
            if not is_fi_site and not has_recipe_signal and len(matched) < 2:
                continue

            sc = len(matched) * 4.0 + (4.0 if is_fi_site else 0.0) + (2.0 if has_recipe_signal else 0.0) + max(0.0, 2.0 - idx * 0.15)
            src_label = "Finnish Web" if is_fi_site else "Bing (FI)"
            if best is None or sc > best[0]:
                best = (sc, obj, matched, src_label)

        if best:
            _, obj, matched, src_label = best
            return {
                "url": _normalize_img_url(obj["turl"]),
                "source": src_label,
                "query": query,
                "matched_title": (obj.get("t") or "").strip()[:140],
                "matched_keywords": matched,
            }
    except Exception:
        with _LOCK:
            _BING_CONSEC_FAILS += 1
            if _BING_CONSEC_FAILS >= 5:
                _BING_DISABLED = True
    return None


def _fallback_keywords(title_fi: str, title_en: str, category: str, is_veg: bool, is_pork: bool) -> list[str]:
    low = f"{title_fi} {title_en} {category}".lower()
    cat_low = (category or "").lower()

    if "soup" in cat_low or re.search(r"\bkeitto\w*", low):
        if "herne" in low:
            return ["hernekeitto", "sosekeitto"]
        if re.search(r"\b(?:kala\w*|lohi\w*|lohta)\b", low):
            return ["kalakeitto", "lohikeitto"]
        return ["kasvissosekeitto", "kasviskeitto"] if is_veg else ["sosekeitto", "liwakeitto"]
    if "salad" in cat_low or re.search(r"\bsalaatti\w*", low):
        return ["salaatti", "perunasalaatti"]
    if "dessert" in cat_low or re.search(r"\b(?:cake|pie|mousse|quark|pancake|kakku\w*|piirak\w*|rahka\w*|vaahto\w*|jälkiruoka|lettu\w*)\b", low):
        if re.search(r"lettu|pannukak", low):
            return ["pannukakku", "letut"]
        if re.search(r"kakku|cake", low):
            return ["juustokakku", "täytekakku"]
        return ["marjarahka", "kiisseli"]
    if is_veg:
        if "tofu" in low:
            return ["tofu", "kasvispihvit", "kasvispata"]
        if "lasagn" in low:
            return ["sienilasagne", "lasagne", "kasvispata"]
        if re.search(r"pyöryk|pulla|pihvi", low):
            return ["kasvispyörykät", "kasvispihvit", "kasvispata"]
        return ["kasvispihvit", "kasvispata", "papupata", "tofu"]
    if is_pork:
        return ["possu", "porsaanleike", "nyhtöpossu", "kinkkupasta"]
    if re.search(r"\b(?:chicken|kana\w*|broiler\w*)\b", low):
        return ["kanafilee", "kanakastike", "broileripata"]
    if re.search(r"\b(?:salmon|cod|fish|lohi\w*|lohta|kirjoloh\w*|turska\w*|kala\w*|muik\w*|silak\w*)\b", low):
        return ["loimulohi", "uunilohi", "paistetut muikut"]
    if re.search(r"\b(?:glögi\w*|mulled|kahvi\w*|coffee)\b", low):
        return ["glögi", "joulutorttu"]
    if re.search(r"\b(?:sandwich|subway|patonki\w*|leipä\w*|bread)\b", low):
        return ["patonki", "saaristolaisleipä"]
    if re.search(r"\b(?:beef|nauta|naudan\w*|hirvi\w*|lihapulla\w*|meatball\w*|jauheliha\w*|pihvi\w*)\b", low):
        return ["jauhelihapihvit", "naudanliha", "lihapyörykät"]
    if re.search(r"\b(?:cheese|juusto\w*)\b", low):
        return ["juustotarjotin", "juusto"]
    return ["lasagne", "pasta"]


def _finnish_category_fallback(title_fi: str, title_en: str, category: str, is_veg: bool, is_pork: bool) -> dict | None:
    """Fallback to broad Finnish dish categories on Finnish recipe websites (never Wikipedia)."""
    cat_kws = _fallback_keywords(title_fi, title_en, category, is_veg, is_pork)
    sites = [
        ("Kotiliesi.fi", "https://kotiliesi.fi/wp-json/wp/v2/resepti"),
        ("Martat.fi", "https://www.martat.fi/wp-json/wp/v2/recipe"),
        ("Kinuskikissa.fi", "https://www.kinuskikissa.fi/wp-json/wp/v2/posts"),
    ]
    all_hits: list[tuple[float, dict]] = []
    for cat_kw in cat_kws[:2]:
        for sname, surl in sites:
            site_hits = _wp_search_site(sname, surl, cat_kw, [cat_kw], is_veg=is_veg, is_pork=is_pork, title_fi=title_fi)
            if site_hits:
                all_hits.extend(site_hits)
        if len({h[1]["url"] for h in all_hits}) >= 3:
            break
    return _merge_scored_candidates(all_hits, limit=5)


def _is_cached_entry_valid(entry: dict, is_veg: bool, is_pork: bool) -> bool:
    url = entry.get("url") or ""
    matched_title = entry.get("matched_title") or ""
    src = entry.get("source") or ""
    if not url or not matched_title:
        return False
    # Reject any legacy Wikipedia/Wikimedia/TheMealDB entries so only Finnish-site results remain
    if src in ("Wikipedia", "Wikimedia Commons", "TheMealDB"):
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


def _clean_candidate_dict(cand: dict) -> dict:
    return {k: v for k, v in cand.items() if k != "_text_score"}


def fetch_dish_image(
    title_en: str,
    category: str = "",
    is_veg: bool = False,
    is_pork: bool = False,
    save_verified: bool = False,
    title_fi: str = "",
    protein_type: str = "",
    is_main_course: bool = True,
) -> dict:
    """Return an AI-verified culinary food photo from Finnish & international recipe sites."""
    query = build_food_query(title_en, category=category, is_veg=is_veg, title_fi=title_fi)
    kws = _extract_fi_keywords(title_fi, title_en)
    key = f"sig2:{'veg:' if is_veg else ''}{'pork:' if is_pork else ''}{(protein_type or '').lower()}:{query.lower()}"

    with _LOCK:
        verified = _load_verified()
        if key in verified and _is_cached_entry_valid(verified[key], is_veg, is_pork):
            return {**verified[key], "google_images_url": google_images_link(title_en, title_fi)}
        cache = _load_cache()
        if key in cache and _is_cached_entry_valid(cache[key], is_veg, is_pork):
            return {**cache[key], "google_images_url": google_images_link(title_en, title_fi)}

    use_ai = is_ai_evaluator_available()
    pool_cands: list[dict] = []
    seen_urls: set[str] = set()

    def _add_cands(items: list[dict]) -> None:
        for item in items:
            u = item.get("url") or ""
            if u and u not in seen_urls:
                seen_urls.add(u)
                pool_cands.append(item)

    # 1 & 2. Fetch Finnish + international culinary candidates and interleave them cleanly
    fi_res = _search_finnish_sites(title_fi, title_en, category, is_veg=is_veg, is_pork=is_pork)
    fi_cands = (fi_res.get("candidates") or [fi_res]) if fi_res else []
    en_cands = _search_en_culinary_sites(title_en, category, is_veg=is_veg, is_pork=is_pork)
    interleaved: list[dict] = []
    for idx in range(max(len(fi_cands), len(en_cands))):
        if idx < len(en_cands) and (is_asian_or_en := any(w in (title_en or "").lower() for w in ("beef and broccoli", "cashew", "teriyaki", "white fish", "fried fish", "cauliflower", "orange chicken", "butter chicken", "tikka masala", "christmas"))):
            interleaved.append(en_cands[idx])
        if idx < len(fi_cands):
            interleaved.append(fi_cands[idx])
        if idx < len(en_cands) and not is_asian_or_en:
            interleaved.append(en_cands[idx])
    _add_cands(interleaved)

    # 3. Secondary Finnish Bing fallback if recipe APIs yielded < 2 candidates
    if len(pool_cands) < 2:
        bing_res = _search_bing_finnish(query, kws, is_veg=is_veg, is_pork=is_pork)
        if bing_res:
            _add_cands([bing_res])

    # 4. Broad category fallback if candidate pool is still empty or small
    if len(pool_cands) < 2:
        fb_res = _finnish_category_fallback(title_fi, title_en, category, is_veg=is_veg, is_pork=is_pork)
        if fb_res:
            _add_cands(fb_res.get("candidates") or [fb_res])

    # 5. AI Vision evaluation (OpenCLIP pixel-by-pixel filtering & ranking)
    if pool_cands and use_ai:
        evaluated = evaluate_candidates_with_ai(
            pool_cands[:12],
            title_en=title_en,
            title_fi=title_fi,
            category=category,
            protein_type=protein_type or ("Vegetarian" if is_veg else ("Pork" if is_pork else "")),
            is_main_course=is_main_course,
        )
        if evaluated:
            pool_cands = evaluated
        else:
            # If every candidate failed strict AI gate, try broad category fallback and AI-verify it
            fb_res = _finnish_category_fallback(title_fi, title_en, category, is_veg=is_veg, is_pork=is_pork)
            if fb_res:
                fb_eval = evaluate_candidates_with_ai(
                    fb_res.get("candidates") or [fb_res],
                    title_en=title_en,
                    title_fi=title_fi,
                    category=category,
                    protein_type=protein_type or ("Vegetarian" if is_veg else ("Pork" if is_pork else "")),
                    is_main_course=is_main_course,
                )
                pool_cands = fb_eval or (fb_res.get("candidates") or [fb_res])

    if pool_cands:
        cleaned_cands = [_clean_candidate_dict(c) for c in pool_cands[:4]]
        result = dict(cleaned_cands[0])
        result["candidates"] = cleaned_cands
    else:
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

    return {**result, "google_images_url": google_images_link(title_en, title_fi)}


def enrich_dishes_with_images(
    dishes: list[dict],
    max_workers: int = 10,
    save_verified: bool = False,
) -> None:
    """Populate image_url, image_source, matched_title, and google_images_url concurrently."""
    unique_items: dict[tuple[str, str, str, bool, bool, str, bool], tuple[str, str]] = {}
    for d in dishes:
        t_en = d.get("title_en") or ""
        t_fi = d.get("title_fi") or ""
        if t_en or t_fi:
            cat = d.get("category") or ""
            ptype = d.get("protein_type") or ""
            is_veg = ptype in ("Vegan", "Vegetarian")
            is_pork = d.get("pork_status") in ("confirmed", "likely")
            is_main = bool(d.get("is_main_course", True))
            unique_items[(t_en, t_fi, cat, is_veg, is_pork, ptype, is_main)] = (t_en, t_fi)

    results: dict[tuple[str, str, str, bool, bool, str, bool], dict] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(fetch_dish_image, t_en, cat, veg, pork, save_verified, t_fi, ptype, is_main): (t_en, t_fi, cat, veg, pork, ptype, is_main)
            for (t_en, t_fi, cat, veg, pork, ptype, is_main) in unique_items
        }
        for fut, key in futures.items():
            try:
                results[key] = fut.result()
            except Exception:
                results[key] = {
                    "url": "",
                    "source": "none",
                    "query": build_food_query(key[0], key[2], key[3], key[1]),
                    "matched_title": "",
                    "matched_keywords": [],
                    "google_images_url": google_images_link(key[0], key[1]),
                }

    for d in dishes:
        t_en = d.get("title_en", "")
        t_fi = d.get("title_fi", "")
        cat = d.get("category") or ""
        ptype = d.get("protein_type") or ""
        is_veg = ptype in ("Vegan", "Vegetarian")
        is_pork = d.get("pork_status") in ("confirmed", "likely")
        is_main = bool(d.get("is_main_course", True))
        info = results.get((t_en, t_fi, cat, is_veg, is_pork, ptype, is_main))
        if info:
            d["image_url"] = info.get("url", "")
            d["image_source"] = info.get("source", "")
            d["image_query"] = info.get("query", "")
            d["image_matched_title"] = info.get("matched_title", "")
            d["image_matched_keywords"] = info.get("matched_keywords", [])
            d["google_images_url"] = info.get("google_images_url", "")
            if "ai_score" in info:
                d["image_ai_score"] = info["ai_score"]
            d["_image_candidates"] = info.get("candidates", [])
        else:
            d["image_url"] = ""
            d["image_source"] = ""
            d["image_query"] = ""
            d["image_matched_title"] = ""
            d["image_matched_keywords"] = []
            d["google_images_url"] = google_images_link(t_en, t_fi)
            d["_image_candidates"] = []


def deduplicate_day_images(restaurants: list[dict]) -> None:
    """Use verified alternate candidates to avoid duplicate photos on the same weekday."""
    days_seen: set[str] = set()
    for r in restaurants:
        days_seen.update((r.get("days") or {}).keys())

    for day in sorted(days_seen):
        day_dishes: list[dict] = []
        for r in restaurants:
            day_data = (r.get("days") or {}).get(day) or {}
            day_dishes.extend(day_data.get("dishes") or [])

        day_dishes.sort(key=lambda x: (0 if x.get("is_main_course") else 1))
        used_urls: set[str] = set()

        for d in day_dishes:
            cands = d.pop("_image_candidates", None) or []
            cur_url = d.get("image_url") or ""
            if cur_url and cur_url not in used_urls:
                used_urls.add(cur_url)
                continue

            replacement: dict | None = None
            for cand in cands:
                u = cand.get("url") or ""
                if u and u not in used_urls and cand.get("ai_verdict", "ok") == "ok":
                    replacement = cand
                    break

            if replacement:
                d["image_url"] = replacement.get("url", "")
                d["image_source"] = replacement.get("source", "")
                d["image_query"] = replacement.get("query", "")
                d["image_matched_title"] = replacement.get("matched_title", "")
                d["image_matched_keywords"] = replacement.get("matched_keywords", [])
                if "ai_score" in replacement:
                    d["image_ai_score"] = replacement["ai_score"]
                used_urls.add(d["image_url"])
            elif cur_url:
                used_urls.add(cur_url)


def audit_dishes_images(restaurants: list[dict]) -> dict:
    """Automated audit verifying Finnish-website food images, diet safety, and zero spam."""
    all_dishes: list[dict] = []
    for r in restaurants:
        for day_data in (r.get("days") or {}).values():
            all_dishes.extend(day_data.get("dishes") or [])

    issues: list[str] = []
    warnings: list[str] = []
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
                warnings.append(f"Missing image URL on main course: {title_en}")
            continue

        if not matched_title:
            issues.append(f"Missing matched_title provenance on: {title_en}")
        if "wikipedia.org" in img_url or "wikimedia.org" in img_url:
            issues.append(f"Forbidden Wikipedia/Wikimedia image for '{title_en}': {img_url}")
        if _NON_FOOD_SPAM_RE.search(matched_title) or _NON_FOOD_SPAM_RE.search(img_url):
            issues.append(f"Non-food spam hit for '{title_en}': '{matched_title}' ({img_url})")
        if is_veg and _MEAT_WORDS_RE.search(matched_title):
            issues.append(f"Veg dish matched meat photo for '{title_en}': '{matched_title}'")

        if "mm.bing.net" in img_url:
            bucket = url_to_info.setdefault(img_url, {"queries": set(), "cats": set()})
            bucket["queries"].add(img_query)
            bucket["cats"].add(dish_cat)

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

    if coverage < 0.95:
        warnings.append(f"Overall image coverage below 95%: {with_images}/{len(all_dishes)} ({coverage:.1%})")
    if mains_with_images < mains_total:
        warnings.append(f"Main course image coverage incomplete: {mains_with_images}/{mains_total}")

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
