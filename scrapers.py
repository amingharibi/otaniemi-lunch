"""Live menu scrapers and concurrent orchestrator for all 5 Otaniemi lunch restaurants."""

from __future__ import annotations

import html
import http.cookiejar
import json
import os
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html.parser import HTMLParser
from typing import Any

from image_fetcher import deduplicate_day_images, enrich_dishes_with_images
from pork_detector import analyze_dish, ensure_daily_excellent_choice
from translator import clean_english_typos, translate_fi_to_en

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
MENUS_CACHE_PATH = os.path.join(CACHE_DIR, "menus_cache.json")
_CACHE_LOCK = threading.Lock()
_CACHE_TTL_SECONDS = 900  # 15 minutes

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
FI_TO_EN_DAYS = {
    "MAANANTAI": "Monday",
    "TIISTAI": "Tuesday",
    "KESKIVIIKKO": "Wednesday",
    "TORSTAI": "Thursday",
    "PERJANTAI": "Friday",
}

# Trailing or inline diet/allergen tokens on Mau-kas menu lines (e.g., "G, M, SO, VS, (KO)" or "G, L/M")
_MAUKAS_CODE_TOKEN = r"\(?(?:VEG|Veg|KA|KO|SO|VS|PA|PÄ|SE|VL|G|M|L|K)(?:/(?:VEG|Veg|KA|KO|SO|VS|PA|PÄ|SE|VL|G|M|L|K))*\)?"
_MAUKAS_TRAILING_CODES_RE = re.compile(
    rf"(?:[\s,]+{_MAUKAS_CODE_TOKEN}\*?)+(?:\s*\*+)?\s*$"
)
_MAUKAS_INLINE_CODES_RE = re.compile(
    rf"\s+{_MAUKAS_CODE_TOKEN}\*?(?:[\s,]+\s*{_MAUKAS_CODE_TOKEN}\*?)+"
)
_PORTION_PARENS_RE = re.compile(
    r"\s*\(\s*\d+\s*(?:pp\.?|pcs?\.?|kpl|pieces?|filee?t?(?:\s*per\s*portion|/annos)?|fillets?(?:\s*per\s*portion)?)\s*\)",
    re.IGNORECASE,
)


def _http_get_json(url: str, timeout: int = 12) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (OtaniemiLunchBoard/1.0)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class _MaukasContentParser(HTMLParser):
    """Extracts <p> paragraphs inside the menu <div id="content..."> block."""

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[list[str]] = []
        self._in_content_div = False
        self._div_depth = 0
        self._current_block: list[str] = []
        self._in_p = False
        self._p_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_dict = dict(attrs)
        cls = attr_dict.get("class") or ""
        if tag == "div":
            if not self._in_content_div and "content" in cls.split():
                self._in_content_div = True
                self._div_depth = 1
                self._current_block = []
            elif self._in_content_div:
                self._div_depth += 1
        elif self._in_content_div and tag == "p":
            self._in_p = True
            self._p_parts = []
        elif self._in_content_div and self._in_p and tag == "br":
            self._p_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._in_content_div and tag == "p" and self._in_p:
            self._in_p = False
            txt = html.unescape("".join(self._p_parts)).replace("\xa0", " ").strip()
            if txt:
                self._current_block.append(txt)
        elif self._in_content_div and tag == "div":
            self._div_depth -= 1
            if self._div_depth <= 0:
                self._in_content_div = False
                if self._current_block:
                    self.blocks.append(self._current_block)
                    self._current_block = []

    def handle_data(self, data: str) -> None:
        if self._in_content_div and self._in_p:
            self._p_parts.append(data)


def _build_day_summary(dishes: list[dict]) -> dict[str, Any]:
    mains = [d for d in dishes if d.get("is_main_course")]
    others = [d for d in dishes if not d.get("is_main_course")]

    pork_mains = [
        {"title_en": d["title_en"], "pork_status": d["pork_status"], "reasons": d["pork_reasons"]}
        for d in mains
        if d.get("pork_status") in ("confirmed", "likely")
    ]
    pork_others = [
        {"title_en": d["title_en"], "pork_status": d["pork_status"], "reasons": d["pork_reasons"]}
        for d in others
        if d.get("pork_status") in ("confirmed", "likely")
    ]

    meat_fish_mains = sum(
        1
        for d in mains
        if d.get("protein_type") not in ("Vegan", "Vegetarian")
    )
    veg_mains = len(mains) - meat_fish_mains
    beef_mains = sum(1 for d in mains if d.get("protein_type") in ("Beef", "Chicken & Beef"))
    chicken_mains = sum(1 for d in mains if d.get("protein_type") in ("Chicken", "Chicken & Beef"))

    return {
        "has_pork_in_mains": len(pork_mains) > 0,
        "has_pork_anywhere": (len(pork_mains) + len(pork_others)) > 0,
        "pork_dishes_mains": pork_mains,
        "pork_dishes_other": pork_others,
        "main_count": len(mains),
        "meat_fish_main_count": meat_fish_mains,
        "veg_main_count": veg_mains,
        "beef_main_count": beef_mains,
        "chicken_main_count": chicken_mains,
    }


def _classify_sodexo_course(raw_category: str, title_en: str, title_fi: str) -> tuple[str, bool]:
    cat_low = (raw_category or "").lower()
    title_low = f"{title_en} {title_fi}".lower()
    if "jälkiruoka" in cat_low or "dessert" in cat_low:
        return "Dessert", False
    if "keittolounas" in cat_low or "soup" in cat_low:
        return "Soup", False
    if "salaatti" in cat_low or "salad" in cat_low:
        return "Daily Salad", False
    if "subway" in title_low:
        return "Sandwich / Subway", False
    if "vegaani" in cat_low or "kasvis" in cat_low:
        return "Veg / Vegan Main", True
    if "grill" in cat_low:
        return "Grill Main", True
    if "bowl" in cat_low:
        return "Bowl Main", True
    if "buffet" in cat_low:
        return "Buffet Main", True
    return "Main Course", True


def _scrape_sodexo(
    rest_id: str,
    name: str,
    node_id: int,
    url: str,
    address: str,
    hours: str,
    price_tier: str,
    price_summary: str,
    student_price: str,
    is_portion_limited: bool,
    exclude_categories: tuple[str, ...] = (),
) -> dict[str, Any]:
    api_url = f"https://www.sodexo.fi/en/ruokalistat/output/weekly_json/{node_id}"
    data = _http_get_json(api_url)
    timeperiod = (data.get("timeperiod") or "").strip()
    days_map: dict[str, dict[str, Any]] = {
        day: {"date": day, "theme": "", "dishes": [], "summary": _build_day_summary([])}
        for day in WEEKDAYS
    }

    for entry in data.get("mealdates") or []:
        day_name = (entry.get("date") or "").strip()
        if day_name not in days_map:
            continue
        courses = entry.get("courses") or {}
        if isinstance(courses, dict):
            ordered = [courses[k] for k in sorted(courses.keys(), key=lambda x: int(x) if str(x).isdigit() else 999)]
        elif isinstance(courses, list):
            ordered = courses
        else:
            ordered = []

        dishes: list[dict[str, Any]] = []
        for idx, c in enumerate(ordered):
            title_fi = re.sub(r"\s*\n+\s*", ", ", (c.get("title_fi") or "").strip()).strip(" ,")
            title_en_raw = re.sub(r"\s*\n+\s*", ", ", (c.get("title_en") or "").strip()).strip(" ,")
            combined_check = f"{title_fi} {title_en_raw}".lower()
            if not combined_check or "loppuunmyyty" in combined_check or "sold out" in combined_check:
                continue

            if title_en_raw:
                title_en = clean_english_typos(title_en_raw)
            else:
                title_en = clean_english_typos(translate_fi_to_en(title_fi))

            raw_cat = (c.get("category") or "").strip()
            if exclude_categories and any(ex in raw_cat.lower() for ex in exclude_categories):
                continue
            category_en, is_main = _classify_sodexo_course(raw_cat, title_en, title_fi)

            # Diet codes
            dc_str = c.get("dietcodes") or c.get("properties") or ""
            diet_codes = [x.strip() for x in re.split(r"[,\s]+", dc_str) if x.strip()]

            # Allergens & Recipes
            add_info = c.get("additionalDietInfo") or {}
            allergens_en = (add_info.get("allergens_en") or add_info.get("allergens") or "").strip()
            allergens_fi = (add_info.get("allergens_fi") or "").strip()
            diet_icons = [str(u).strip() for u in (add_info.get("dietcodeImages") or []) if u]

            recipes = c.get("recipes") or {}
            ing_parts: list[str] = []
            nutrients_parts: list[str] = []
            if isinstance(recipes, dict):
                for r in recipes.values():
                    r_name = (r.get("name") or "").strip()
                    r_ing = r.get("ingredients")
                    if isinstance(r_ing, str) and r_ing.strip():
                        ing_parts.append(f"{r_name}: {r_ing.strip()}")
                    elif r_name:
                        ing_parts.append(r_name)
                    if isinstance(r.get("nutrients"), str) and r["nutrients"].strip() and not nutrients_parts:
                        nutrients_parts.append(r["nutrients"].strip())
            ingredients_text = " | ".join(ing_parts)

            analysis = analyze_dish(
                title_en=title_en,
                title_fi=title_fi,
                allergens=f"{allergens_en} {allergens_fi}",
                ingredients=ingredients_text,
                diet_codes=diet_codes,
                raw_category=raw_cat,
                is_portion_limited=is_portion_limited,
                is_main_course=is_main,
                diet_icons=diet_icons,
            )

            # Clean parenthetical piece markers from display title when extracted into badge
            display_title_en = _PORTION_PARENS_RE.sub("", title_en).strip() if analysis.get("piece_count") else title_en

            dishes.append(
                {
                    "id": f"{rest_id}-{day_name[:3].lower()}-{idx}",
                    "title_en": display_title_en,
                    "title_fi": title_fi,
                    "category": category_en,
                    "raw_category": raw_cat,
                    "is_main_course": is_main,
                    "price": (c.get("price") or "").strip() or student_price,
                    "diet_codes": diet_codes,
                    "allergens_en": allergens_en,
                    "ingredients_summary": ingredients_text[:900] if ingredients_text else "",
                    "nutrients": nutrients_parts[0] if nutrients_parts else "",
                    **analysis,
                }
            )

        days_map[day_name]["dishes"] = dishes
        days_map[day_name]["summary"] = _build_day_summary(dishes)

    return {
        "id": rest_id,
        "name": name,
        "url": url,
        "address": address,
        "hours": hours,
        "price_tier": price_tier,
        "price_summary": price_summary,
        "student_price": student_price,
        "is_portion_limited": is_portion_limited,
        "timeperiod": timeperiod,
        "status": "ok",
        "error": None,
        "days": days_map,
    }


def _classify_maukas_line(line_text: str, main_idx_so_far: int) -> tuple[str, bool]:
    low = line_text.lower()
    if "keitto" in low or re.search(r"\bsoup\b", low):
        return "Soup", False
    if "salaatti" in low or re.search(r"\bsalad\b", low):
        return "Salad", False
    if any(
        k in low
        for k in (
            "rahka",
            "piirakka",
            "mousse",
            "pannukak",
            "pancake",
            "kakku",
            "cake",
            "vanukas",
            "kiisseli",
            "jäätelö",
            "ice cream",
            "sorbet",
            "crumble",
            "jälkiruoka",
            "dessert",
            "vaahto",
            "pulla",
            "muffin",
            "smoothie",
            "eton mess",
        )
    ):
        return "Dessert", False
    if "paistos" in low and any(f in low for f in ("raparperi", "omena", "marja", "kaura", "persikka", "mustikka", "puolukka", "luumu", "karviais")):
        return "Dessert", False
    if main_idx_so_far == 0:
        return "Veg Main", True
    return "Main Course", True


def _fetch_maukas_day_blocks(opener: urllib.request.OpenerDirector, url: str, day_map: dict[str, str], week_prefix: str) -> tuple[str, dict[str, list[str]]]:
    raw_html = opener.open(url, timeout=12).read().decode("utf-8", "ignore")
    parser = _MaukasContentParser()
    parser.feed(raw_html)

    day_keys_upper = {k.upper() for k in day_map}
    menu_paragraphs: list[str] = []
    for block in parser.blocks:
        found_days = {re.sub(r"\s+", " ", p).strip().upper() for p in block}
        if len(found_days & day_keys_upper) >= 2:
            menu_paragraphs = block
            break

    if not menu_paragraphs:
        return "", {d: [] for d in WEEKDAYS}

    timeperiod = ""
    current_day: str | None = None
    day_lines: dict[str, list[str]] = {d: [] for d in WEEKDAYS}
    for p in menu_paragraphs:
        clean_p = re.sub(r"\s+", " ", p).strip()
        if not clean_p:
            continue
        upper_p = clean_p.upper()
        if upper_p.startswith(week_prefix):
            timeperiod = clean_p
            continue
        if upper_p in day_map:
            current_day = day_map[upper_p]
            continue
        if current_day:
            day_lines[current_day].append(clean_p)
    return timeperiod, day_lines


def _strip_maukas_codes(line: str) -> tuple[str, list[str]]:
    diet_codes: list[str] = []
    m_trail = _MAUKAS_TRAILING_CODES_RE.search(line)
    clean_dish = line
    if m_trail:
        diet_codes = re.findall(r"(?:VEG|Veg|KA|KO|SO|VS|PA|PÄ|SE|VL|G|M|L|K)", m_trail.group(0))
        clean_dish = line[: m_trail.start()].strip(" ,-*")
    else:
        m_mid = _MAUKAS_INLINE_CODES_RE.search(line)
        if m_mid:
            diet_codes = re.findall(r"(?:VEG|Veg|KA|KO|SO|VS|PA|PÄ|SE|VL|G|M|L|K)", m_mid.group(0))
            clean_dish = (line[: m_mid.start()] + " " + line[m_mid.end() :]).strip(" ,-*")
    clean_dish = re.sub(r"\s*\*\s*$", "", clean_dish).strip()
    return clean_dish, diet_codes


def _scrape_maukas(
    rest_id: str,
    name: str,
    page_url: str,
    en_page_url: str,
    public_url: str,
    address: str,
    hours: str,
) -> dict[str, Any]:
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", "Mozilla/5.0 (OtaniemiLunchBoard/1.0)")]
    bootstrap_url = (
        "https://www.mau-kas.fi/style_set_ext_id-muuttujan%20asettaja.html"
        "?style_set_ext_id=6&redirect_url=" + urllib.parse.quote(en_page_url, safe="")
    )
    opener.open(bootstrap_url, timeout=12).read()

    en_day_map = {d.upper(): d for d in WEEKDAYS}
    en_period, en_day_lines = _fetch_maukas_day_blocks(opener, en_page_url, en_day_map, "WEEK")
    fi_period, fi_day_lines = _fetch_maukas_day_blocks(opener, page_url, FI_TO_EN_DAYS, "VIIKKO")

    has_en_menu = any(en_day_lines.values())
    if not has_en_menu and not any(fi_day_lines.values()):
        raise RuntimeError(f"Could not find weekly menu block on {en_page_url}")

    timeperiod = en_period or fi_period
    days_map: dict[str, dict[str, Any]] = {}
    for day_name in WEEKDAYS:
        en_lines = en_day_lines.get(day_name) or []
        fi_lines = fi_day_lines.get(day_name) or []
        use_lines = en_lines if en_lines else fi_lines
        use_official_en = bool(en_lines)

        dishes: list[dict[str, Any]] = []
        main_seen = 0
        for idx, line in enumerate(use_lines):
            clean_text, diet_codes = _strip_maukas_codes(line)
            if not clean_text:
                continue

            if use_official_en:
                title_en = clean_english_typos(clean_text)
                if idx < len(fi_lines):
                    dish_fi, fi_codes = _strip_maukas_codes(fi_lines[idx])
                    if not diet_codes and fi_codes:
                        diet_codes = fi_codes
                else:
                    dish_fi = ""
            else:
                dish_fi = clean_text
                title_en = clean_english_typos(translate_fi_to_en(clean_text))

            cat_en, is_main = _classify_maukas_line(f"{title_en} {dish_fi}", main_seen)
            if is_main:
                main_seen += 1

            price_str = "€11.00" if cat_en == "Soup" else ("€12.00" if cat_en == "Salad" else ("€11.50" if cat_en == "Veg Main" else "€13.00 buffet (€11.70 student)"))

            analysis = analyze_dish(
                title_en=title_en,
                title_fi=dish_fi,
                allergens="",
                ingredients="",
                diet_codes=diet_codes,
                raw_category=cat_en,
                is_portion_limited=False,
                is_main_course=is_main,
            )

            dishes.append(
                {
                    "id": f"{rest_id}-{day_name[:3].lower()}-{idx}",
                    "title_en": title_en,
                    "title_fi": dish_fi,
                    "category": cat_en,
                    "raw_category": cat_en,
                    "is_main_course": is_main,
                    "price": price_str,
                    "diet_codes": diet_codes,
                    "allergens_en": "",
                    "ingredients_summary": "",
                    "nutrients": "",
                    **analysis,
                }
            )

        days_map[day_name] = {
            "date": day_name,
            "theme": "",
            "dishes": dishes,
            "summary": _build_day_summary(dishes),
        }

    return {
        "id": rest_id,
        "name": name,
        "url": public_url,
        "address": address,
        "hours": hours,
        "price_tier": "over10",
        "price_summary": "€13.00 buffet (€11.70 student -10%) / €11.50 veg / €11.00 soup",
        "student_price": "€11.70",
        "is_portion_limited": False,
        "timeperiod": timeperiod,
        "status": "ok",
        "error": None,
        "days": days_map,
    }


def _scrape_dylan_waves() -> dict[str, Any]:
    api_url = "https://lounastaja.app/api/v1/widget/a6bfa075-53b5-4fab-96a2-3b77a3a5def3/qo3FERn0vCaGfS8AO4lu"
    payload = _http_get_json(api_url)
    week = (payload.get("data") or {}).get("week") or {}
    timeperiod = ((week.get("weekDate") or {}).get("en") or week.get("dateRange") or "").strip()

    days_map: dict[str, dict[str, Any]] = {
        day: {"date": day, "theme": "", "dishes": [], "summary": _build_day_summary([])}
        for day in WEEKDAYS
    }

    for day_obj in week.get("days") or []:
        day_name = ((day_obj.get("dayName") or {}).get("en") or "").strip()
        if day_name not in days_map:
            continue

        theme_parts: list[str] = []
        dishes: list[dict[str, Any]] = []

        for idx, item in enumerate(day_obj.get("lunches") or []):
            title_obj = item.get("title") or {}
            title_fi = (title_obj.get("fi") or "").strip()
            title_en_raw = (title_obj.get("en") or "").strip()
            lunch_type = (item.get("lunchType") or "").strip()

            if not lunch_type:
                if title_en_raw or title_fi:
                    theme_parts.append(title_en_raw or translate_fi_to_en(title_fi))
                continue

            title_en = clean_english_typos(title_en_raw) if title_en_raw else clean_english_typos(translate_fi_to_en(title_fi))

            if lunch_type == "Kotiruoka":
                cat_en, is_main = "Main Course", True
            elif lunch_type == "Kasvisruoka":
                cat_en, is_main = "Veg Main", True
            elif lunch_type == "Keitto":
                cat_en, is_main = "Soup", False
            elif lunch_type == "Lisuke":
                cat_en, is_main = "Side Dish", False
            elif lunch_type == "Jälkiruoka":
                cat_en, is_main = "Dessert", False
            else:
                cat_en, is_main = lunch_type, False

            diet_codes = [
                (a.get("abbreviation") or {}).get("en") or (a.get("abbreviation") or {}).get("fi") or ""
                for a in (item.get("allergens") or [])
            ]
            diet_codes = [d for d in diet_codes if d]

            np = item.get("normalPrice") or {}
            price_val = (np.get("price") or "").strip()
            unit_val = ((np.get("unit") or {}).get("en") or "€").strip()
            price_str = f"€{price_val}" if price_val else ("Included in buffet" if cat_en in ("Side Dish", "Dessert") else "")

            # Strip trailing inline codes like "L G Nuts" from title_en for cleaner display
            title_en_clean = re.sub(r"\s+(?:[LMGK]|Veg|Nuts|VL)(?:\s+[LMGK]|Veg|Nuts|VL)*$", "", title_en).strip()

            dylan_tags: list[str] = []
            for tg in item.get("tags") or []:
                dylan_tags.append(str(tg.get("id") or ""))
                dylan_tags.append(str((tg.get("description") or {}).get("en") or ""))
                dylan_tags.append(str((tg.get("description") or {}).get("fi") or ""))

            analysis = analyze_dish(
                title_en=title_en_clean,
                title_fi=title_fi,
                allergens="",
                ingredients="",
                diet_codes=diet_codes,
                raw_category=lunch_type,
                is_portion_limited=False,
                is_main_course=is_main,
                diet_icons=dylan_tags,
            )

            dishes.append(
                {
                    "id": f"dylan-{day_name[:3].lower()}-{idx}",
                    "title_en": title_en_clean,
                    "title_fi": title_fi,
                    "category": cat_en,
                    "raw_category": lunch_type,
                    "is_main_course": is_main,
                    "price": price_str,
                    "diet_codes": diet_codes,
                    "allergens_en": "",
                    "ingredients_summary": "",
                    "nutrients": "",
                    **analysis,
                }
            )

        days_map[day_name] = {
            "date": day_name,
            "theme": " • ".join(theme_parts),
            "dishes": dishes,
            "summary": _build_day_summary(dishes),
        }

    return {
        "id": "dylan_waves",
        "name": "Waves by Dylan",
        "url": "https://www.dylan.fi/en/waves",
        "address": "Tekniikantie 4 A, 02150 Espoo",
        "hours": "Mon–Fri 10:30–14:00 (Late lunch 13:00–14:00)",
        "price_tier": "over10",
        "price_summary": "€14.90 buffet (€14.00 contract) / €13.60 salad+soup / €7.90 student late lunch (13–14)",
        "student_price": "€14.90 (€7.90 late)",
        "is_portion_limited": False,
        "timeperiod": timeperiod,
        "status": "ok",
        "error": None,
        "days": days_map,
    }


_FACTORY_CODE_GROUP_RE = re.compile(
    r"\(\s*((?:L|VL|G|VE|M|VS|SIS\.?\s*PÄHKINÄÄ|CONT\.?\s*NUTS)(?:\s*\+\s*(?:L|VL|G|VE|M|VS|SIS\.?\s*PÄHKINÄÄ|CONT\.?\s*NUTS))*)\s*\)",
    re.IGNORECASE,
)


def _extract_factory_day_blocks(page_html: str, day_names: list[str]) -> dict[str, tuple[str, list[str]]]:
    """Extract {day_name: (date_str, [line1, line2, ...])} for English or Finnish Factory sections."""
    day_pattern = "|".join(day_names)
    heading_re = re.compile(
        rf"<h3[^>]*>[^<]*?\b({day_pattern})\b[^<]*?(\d{{1,2}}\.\d{{1,2}}\.\d{{4}})[^<]*</h3>",
        re.IGNORECASE,
    )
    matches = list(heading_re.finditer(page_html))
    out: dict[str, tuple[str, list[str]]] = {}

    for i, m in enumerate(matches):
        day_raw = m.group(1)
        date_str = m.group(2)
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else min(len(page_html), start + 3000)
        chunk = page_html[start:end]

        # Skip any optional <h3><img></h3> banner and grab the first <p>...</p> dish block
        p_match = re.search(r"<p[^>]*>(.*?)</p>", chunk, re.DOTALL | re.IGNORECASE)
        if not p_match:
            continue
        inner = p_match.group(1)
        raw_lines = re.split(r"<br\s*/?>", inner, flags=re.IGNORECASE)
        lines: list[str] = []
        for rl in raw_lines:
            txt = html.unescape(re.sub(r"<[^>]+>", " ", rl)).replace("\xa0", " ")
            txt = re.sub(r"\s+", " ", txt).strip()
            if txt:
                lines.append(txt)
        out[day_raw] = (date_str, lines)

    return out


def _classify_factory_dish(title_en: str, primary_codes: list[str]) -> tuple[str, bool]:
    low = title_en.lower()
    if re.search(r"\bsoup\b|keitto", low):
        return "Soup", False
    if re.search(
        r"\b(?:cake|ice\s+cream|quark|dessert|pancakes?|bun|pulla|pie|mousse|crumble|pudding|tart|brownie)\b",
        low,
    ):
        return "Dessert", False
    if "Veg" in primary_codes:
        return "Veg / Vegan Main", True
    return "Buffet Main", True


def _scrape_factory_otaniemi() -> dict[str, Any]:
    page_url = "https://ravintolafactory.com/lounasravintolat/ravintolat/espoo-otaniemi/"
    req = urllib.request.Request(page_url, headers={"User-Agent": "Mozilla/5.0 (OtaniemiLunchBoard/1.0)"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        page_html = resp.read().decode("utf-8", "ignore")

    en_blocks = _extract_factory_day_blocks(page_html, WEEKDAYS)
    fi_blocks = _extract_factory_day_blocks(page_html, list(FI_TO_EN_DAYS.keys()))

    # Build ordered map of Finnish day -> English day
    fi_by_en: dict[str, tuple[str, list[str]]] = {}
    for fi_day, en_day in FI_TO_EN_DAYS.items():
        # Match case-insensitively
        for k, v in fi_blocks.items():
            if k.upper() == fi_day:
                fi_by_en[en_day] = v
                break

    en_by_day: dict[str, tuple[str, list[str]]] = {}
    for en_day in WEEKDAYS:
        for k, v in en_blocks.items():
            if k.lower() == en_day.lower():
                en_by_day[en_day] = v
                break

    if not en_by_day and not fi_by_en:
        raise RuntimeError(f"Could not find weekly menu headings on {page_url}")

    dates: list[str] = []
    for d in WEEKDAYS:
        dt = (en_by_day.get(d) or fi_by_en.get(d) or ("", []))[0]
        if dt:
            dates.append(dt)
    timeperiod = f"{dates[0]} – {dates[-1]}" if len(dates) >= 2 else (dates[0] if dates else "")

    days_map: dict[str, dict[str, Any]] = {}
    for day_name in WEEKDAYS:
        en_lines = (en_by_day.get(day_name) or ("", []))[1]
        fi_lines = (fi_by_en.get(day_name) or ("", []))[1]

        use_lines = en_lines if en_lines else fi_lines
        translated_from_fi = not bool(en_lines)

        dishes: list[dict[str, Any]] = []
        for idx, line in enumerate(use_lines):
            # Extract diet codes from the primary (first) code group on the line
            code_groups = _FACTORY_CODE_GROUP_RE.findall(line)
            primary_codes: list[str] = []
            if code_groups:
                for token in re.split(r"\s*\+\s*", code_groups[0].upper()):
                    norm = "Veg" if token == "VE" else token
                    if norm and norm not in primary_codes:
                        primary_codes.append(norm)

            clean_line = _FACTORY_CODE_GROUP_RE.sub("", line)
            clean_line = re.sub(r"\s+", " ", clean_line).strip(" ,;-")
            if not clean_line:
                continue

            if translated_from_fi:
                title_fi = clean_line
                title_en = clean_english_typos(translate_fi_to_en(clean_line))
            else:
                title_en = clean_english_typos(clean_line)
                if len(fi_lines) == len(en_lines):
                    title_fi = _FACTORY_CODE_GROUP_RE.sub("", fi_lines[idx])
                    title_fi = re.sub(r"\s+", " ", title_fi).strip(" ,;-")
                else:
                    title_fi = ""

            cat_en, is_main = _classify_factory_dish(title_en, primary_codes)
            analysis = analyze_dish(
                title_en=title_en,
                title_fi=title_fi,
                allergens="",
                ingredients="",
                diet_codes=primary_codes,
                raw_category=cat_en,
                is_portion_limited=False,
                is_main_course=is_main,
            )

            dishes.append(
                {
                    "id": f"factory-{day_name[:3].lower()}-{idx}",
                    "title_en": title_en,
                    "title_fi": title_fi,
                    "category": cat_en,
                    "raw_category": cat_en,
                    "is_main_course": is_main,
                    "price": "Included in buffet (€13.20+)",
                    "diet_codes": primary_codes,
                    "allergens_en": "",
                    "ingredients_summary": "",
                    "nutrients": "",
                    **analysis,
                }
            )

        days_map[day_name] = {
            "date": day_name,
            "theme": "",
            "dishes": dishes,
            "summary": _build_day_summary(dishes),
        }

    return {
        "id": "factory_otaniemi",
        "name": "Ravintola Factory Otaniemi",
        "url": page_url,
        "address": "Otakaari 5 (A Grid), 02150 Espoo",
        "hours": "Mon–Fri 10:30–14:00",
        "price_tier": "over10",
        "price_summary": "Lunch buffet (€13.20 w/ 10-pack ticket, €12.40 senior 13–14; salad bar, soup, 3+ warm mains, dessert & coffee)",
        "student_price": "€13.20+ buffet",
        "is_portion_limited": False,
        "timeperiod": timeperiod,
        "status": "ok",
        "error": None,
        "days": days_map,
    }


def _safe_fetch(fn, meta: dict[str, Any]) -> dict[str, Any]:
    try:
        return fn()
    except Exception as exc:
        empty_days = {
            d: {"date": d, "theme": "", "dishes": [], "summary": _build_day_summary([])}
            for d in WEEKDAYS
        }
        return {
            **meta,
            "timeperiod": "",
            "status": "error",
            "error": str(exc),
            "days": empty_days,
        }


def fetch_all_menus(force_refresh: bool = False, save_verified: bool = False) -> dict[str, Any]:
    """Fetch all 6 restaurants concurrently, attach strictly verified food images, and cache on disk."""
    with _CACHE_LOCK:
        if not force_refresh and os.path.exists(MENUS_CACHE_PATH):
            try:
                with open(MENUS_CACHE_PATH, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if time.time() - cached.get("fetched_epoch", 0) < _CACHE_TTL_SECONDS:
                    return cached
            except Exception:
                pass

    jobs = [
        (
            lambda: _scrape_sodexo(
                rest_id="tietotekniikantalo",
                name="Sodexo Aalto Tietotekniikantalo",
                node_id=6754,
                url="https://www.sodexo.fi/en/restaurants/restaurant-aalto-tietotekniikantalo",
                address="Konemiehentie 2, 02150 Espoo",
                hours="Mon–Thu 09:00–18:00 (Fri until 18:00)",
                price_tier="budget",
                price_summary="€3.10 student / €7.35 staff / €9.90 guest (per course, piece limits on meats)",
                student_price="€3.10 / course",
                is_portion_limited=True,
            ),
            {
                "id": "tietotekniikantalo",
                "name": "Sodexo Aalto Tietotekniikantalo",
                "url": "https://www.sodexo.fi/en/restaurants/restaurant-aalto-tietotekniikantalo",
                "address": "Konemiehentie 2, 02150 Espoo",
                "hours": "Mon–Fri 09:00–18:00",
                "price_tier": "budget",
                "price_summary": "€3.10 student / €7.35 staff / €9.90 guest (per course)",
                "student_price": "€3.10 / course",
                "is_portion_limited": True,
            },
        ),
        (
            lambda: _scrape_sodexo(
                rest_id="arvo",
                name="Sodexo Ravintola Arvo",
                node_id=207,
                url="https://www.sodexo.fi/en/restaurants/restaurant-arvo",
                address="Ekonominaukio 1, 02150 Espoo",
                hours="Mon–Fri 11:00–14:00",
                price_tier="over10",
                price_summary="€11.75–€12.85 buffet / €8.45–€10.30 soup / €10.80 salad",
                student_price="€11.75–€12.85",
                is_portion_limited=False,
                exclude_categories=("grill",),
            ),
            {
                "id": "arvo",
                "name": "Sodexo Ravintola Arvo",
                "url": "https://www.sodexo.fi/en/restaurants/restaurant-arvo",
                "address": "Ekonominaukio 1, 02150 Espoo",
                "hours": "Mon–Fri 11:00–14:00",
                "price_tier": "over10",
                "price_summary": "€11.75–€12.85 buffet / €8.45–€10.30 soup / €10.80 salad",
                "student_price": "€11.75–€12.85",
                "is_portion_limited": False,
            },
        ),
        (
            lambda: _scrape_maukas(
                rest_id="nova",
                name="Ravintola Nova Maukas",
                page_url="https://www.mau-kas.fi/nova",
                en_page_url="https://www.mau-kas.fi/en/nova",
                public_url="https://www.mau-kas.fi/en/nova",
                address="Tietotie 3, 02150 Espoo",
                hours="Mon–Fri 10:30–14:00",
            ),
            {
                "id": "nova",
                "name": "Ravintola Nova Maukas",
                "url": "https://www.mau-kas.fi/en/nova",
                "address": "Tietotie 3, 02150 Espoo",
                "hours": "Mon–Fri 10:30–14:00",
                "price_tier": "over10",
                "price_summary": "€13.00 buffet (€11.70 student -10%)",
                "student_price": "€11.70",
                "is_portion_limited": False,
            },
        ),
        (
            lambda: _scrape_maukas(
                rest_id="maukas",
                name="Ravintola Maukas",
                page_url="https://www.mau-kas.fi/maukas",
                en_page_url="https://www.mau-kas.fi/en/maukas",
                public_url="https://www.mau-kas.fi/en/maukas#flowset4961",
                address="Vuorimiehentie 5, 02150 Espoo",
                hours="Mon–Fri 10:30–14:00",
            ),
            {
                "id": "maukas",
                "name": "Ravintola Maukas",
                "url": "https://www.mau-kas.fi/en/maukas#flowset4961",
                "address": "Vuorimiehentie 5, 02150 Espoo",
                "hours": "Mon–Fri 10:30–14:00",
                "price_tier": "over10",
                "price_summary": "€13.00 buffet (€11.70 student -10%)",
                "student_price": "€11.70",
                "is_portion_limited": False,
            },
        ),
        (
            _scrape_dylan_waves,
            {
                "id": "dylan_waves",
                "name": "Waves by Dylan",
                "url": "https://www.dylan.fi/en/waves",
                "address": "Tekniikantie 4 A, 02150 Espoo",
                "hours": "Mon–Fri 10:30–14:00",
                "price_tier": "over10",
                "price_summary": "€14.90 buffet (€14.00 contract)",
                "student_price": "€14.90",
                "is_portion_limited": False,
            },
        ),
        (
            _scrape_factory_otaniemi,
            {
                "id": "factory_otaniemi",
                "name": "Ravintola Factory Otaniemi",
                "url": "https://ravintolafactory.com/lounasravintolat/ravintolat/espoo-otaniemi/",
                "address": "Otakaari 5 (A Grid), 02150 Espoo",
                "hours": "Mon–Fri 10:30–14:00",
                "price_tier": "over10",
                "price_summary": "Lunch buffet (€13.20 w/ 10-pack ticket)",
                "student_price": "€13.20+ buffet",
                "is_portion_limited": False,
            },
        ),
    ]

    with ThreadPoolExecutor(max_workers=6) as pool:
        restaurants = list(pool.map(lambda pair: _safe_fetch(pair[0], pair[1]), jobs))

    # Flatten all dishes to fetch/enrich real food images concurrently
    all_dishes: list[dict] = []
    for r in restaurants:
        for d in (r.get("days") or {}).values():
            all_dishes.extend(d.get("dishes") or [])

    enrich_dishes_with_images(all_dishes, max_workers=6, save_verified=save_verified)
    deduplicate_day_images(restaurants)
    ensure_daily_excellent_choice(restaurants, WEEKDAYS)

    # Pick representative week period label
    periods = [r["timeperiod"] for r in restaurants if r.get("timeperiod")]
    week_label = periods[0] if periods else "Current Week"

    payload = {
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "fetched_epoch": time.time(),
        "week_label": week_label,
        "weekdays": WEEKDAYS,
        "restaurants": restaurants,
    }

    with _CACHE_LOCK:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = MENUS_CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, MENUS_CACHE_PATH)

    return payload
