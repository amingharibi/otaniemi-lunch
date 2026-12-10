"""Finnish- and English-safe pork, protein, and portion-limit analyzer."""

from __future__ import annotations

import re
from typing import Any

# Strip Finnish carrot words before running any pork regex so "porkkana" never matches "pork"
_CARROT_RE = re.compile(r"\bporkkana\w*", re.IGNORECASE)

# Confirmed pork keywords (title, allergens, or recipe ingredients)
_CONFIRMED_EN_RE = re.compile(
    r"\b(?:"
    r"pork|bacon|ham|prosciutto|pancetta|chorizo|salami|pepperoni|"
    r"gammon|lard|carbonara|spareribs?|spare\s+ribs?|pulled\s+pork|"
    r"guanciale|bratwurst|frankfurter|wiener"
    r")\b",
    re.IGNORECASE,
)

_CONFIRMED_FI_RE = re.compile(
    r"\b(?:"
    r"possu\w*|porsaa\w*|porsas\w*|sianliha\w*|sika|sian|"
    r"pekoni\w*|kinkku\w*|kassler\w*|nyhtöpossu\w*|savupotk\w*|"
    r"metvurst\w*|meetvurst\w*|lenkkimakkara\w*|kyljys\w*|"
    r"ribsit|carbonara|chorizo\w*|salami\w*|pepperoni\w*"
    r")\b",
    re.IGNORECASE,
)

# Also catch "sika-" compound words like "sika-nauta"
_SIKA_COMPOUND_RE = re.compile(r"\bsika[-\s]\w*", re.IGNORECASE)

# Explicit non-pork proteins / plant-based markers
_PLANT_ONLY_RE = re.compile(
    r"\b(?:"
    r"vegan|vegaani\w*|kasvis\w*|kasvisruoka|kasvislounas|vegetarian|"
    r"tofu\w*|falafel\w*|soy|soija\w*|quorn|qourn|härkis\w*|härkäpapu\w*|mifu\w*|"
    r"linssi\w*|lentil\w*|bean\w*|papu\w*|pavuista|chickpea\w*|kikherne\w*|"
    r"halloum\w*|feta|goat\s+cheese|vuohenjuusto\w*|palak\s+paneer|sweet\s+potato\s+patt"
    r")\b",
    re.IGNORECASE,
)

_NON_PORK_MEAT_RE = re.compile(
    r"\b(?:"
    r"chicken|kana(?!nmun)\w*|broiler\w*|turkey|kalkkuna\w*|"
    r"beef|nauta|naudan\w*|lamb|karitsa\w*|lammas\w*|reindeer|poro\w*|liver|maksa\w*|"
    r"fish|kala\w*|salmon|lohi\w*|lohta|cod|turska\w*|tuna|tonnikala\w*|"
    r"shrimp|katkarapu\w*|rapu|mussel|simpukka\w*|seafood"
    r")\b",
    re.IGNORECASE,
)

# Likely pork (traditional Finnish sausages & traditional pea soup unless explicitly veg/other meat)
_SAUSAGE_RE = re.compile(
    r"\b(?:uunimakkara\w*|makkara\w*|sausage\w*|nakki\w*|hot\s*dog)\b",
    re.IGNORECASE,
)

_PEA_SOUP_RE = re.compile(
    r"\b(?:hernekeitto\w*|pea\s+soup)\b",
    re.IGNORECASE,
)

_TRADITIONAL_PORK_RE = re.compile(
    r"\b(?:pyttipannu\w*|traditional\s+christmas\s+lunch|perinteinen\s+joululounas|joululounas)\b",
    re.IGNORECASE,
)

_PORK_ICON_RE = re.compile(
    r"(?:possu\.svg|sika\.svg|\bpork\b|\bpig\b|\bpossu\b|\bsika\b)",
    re.IGNORECASE,
)

# Generic minced meat / meatballs without named animal
_GENERIC_MEAT_RE = re.compile(
    r"\b(?:meat\s*balls?|meatballs?|lihapull\w*|minced\s+meat|jauheliha\w*|meatloaf|lihamureke\w*|meat\s+patt\w*|turkey|kalkkuna\w*|liver|maksa\w*)\b",
    re.IGNORECASE,
)

# Protein category patterns for display badges (exclude Finnish kananmuna/kananmunia = egg!)
_CHICKEN_RE = re.compile(r"\b(?:chicken|kana(?!nmun)\w*|broiler\w*)\b", re.IGNORECASE)
_BEEF_RE = re.compile(
    r"\b(?:beef|nauta|naudan\w*|härkä\w*|härän\w*|veal|vasik\w*|"
    r"steak|entrec[oô]te|sirloin|brisket)\b",
    re.IGNORECASE,
)
_FISH_RE = re.compile(
    r"\b(?:fish|kala\w*|salmon|lohi\w*|lohta|cod|turska\w*|tuna|tonnikala\w*|"
    r"trout|rainbow\s+trout|kirjoloh\w*|herring|silak\w*|sill\w*|vendace|muik\w*|"
    r"gravlax|graavi\w*|bouillabaisse|"
    r"shrimp|katkarapu\w*|rapu|mussel|simpukka\w*|seafood|smoked\s+salmon|lämminsavulohi\w*)\b",
    re.IGNORECASE,
)
_VEGAN_RE = re.compile(r"\b(?:vegan|vegaani\w*|veg)\b", re.IGNORECASE)

# Portion / piece count patterns (for Sodexo Tietotekniikantalo and similar)
_PIECE_COUNT_RE = re.compile(
    r"\((\d+)\s*(?:pp\.?|pcs?\.?|kpl|pieces?)\)",
    re.IGNORECASE,
)
_FILLET_COUNT_RE = re.compile(
    r"\((\d+)\s*(?:filee?t?(?:\s*per\s*portion|/annos)?|fillets?(?:\s*per\s*portion)?)\)",
    re.IGNORECASE,
)
# Per-piece gram weight in Sodexo recipe ingredients (e.g., "broiler paistileike 75g", "sika ulkofile leike 140g")
_INGREDIENT_WEIGHT_RE = re.compile(
    r"\b(?:broiler\w*|kana\w*|sika\w*|porsaa\w*|leike\w*|pihvi\w*|uunimakkara\w*|makkara\w*|pyöryk\w*|filee?\w*|rulla\w*|pulla\w*)[^(),\n]{0,40}?(\d{2,3})\s*g\b",
    re.IGNORECASE,
)

# Generous solid-meat mains (not swimming in curry/pasta/stew/soup)
_HIGH_MEAT_FORM_RE = re.compile(
    r"\b(?:"
    r"meat\s*balls?|meatballs?|lihapull\w*|lihapyöryk\w*|"
    r"burgers?|hampurilais\w*|"
    r"meatloaf|meat\s+loaf|lihamureke\w*|"
    r"minced\s+meat\s+patt\w*|jauhelihapihv\w*|beef\s+patt\w*|"
    r"chicken\s+leaf\s+steaks?|leaf\s+steaks?|minute\s+steaks?|lehtipihv\w*|"
    r"chicken\s+kyiv|kievin\s+kana|schnitzel|chicken\s+breast\w*|kanafilee\w*|broilerinfilee\w*|"
    r"roasted\s+chicken|paahdettua\s+kanaa|grilled\s+chicken|grillattua\s+kanaa|"
    r"kai\s+yang|whole\s+chicken|chicken\s+thigh\w*|roast\s+beef|paahtopaisti\w*|"
    r"pork\s+cutlet\w*|porsaanleik\w*|christmas\s+ham|joulukinkku\w*|"
    r"salmon\s+patt\w*|lohipyöryk\w*|herring\s+patt\w*|silakkapihv\w*|"
    r"white\s+fish|fried\s+(?:white\s+)?fish|rainbow\s+trout|kirjoloh\w*|uunikirjoloh\w*|"
    r"orange\s+salmon|(?:oven|baked|grilled|roasted)\s+(?:salmon|trout|fish)|uuniloh\w*|loimuloh\w*|"
    r"vendace|muik\w*"
    r")\b",
    re.IGNORECASE,
)
_SAUCY_EXCLUDE_RE = re.compile(
    r"\b(?:"
    r"soup|keitto|curry(?!\s*(?:[-\w]+\s*){0,4}dipp?)|panang|tikka\s+masala|butter\s+chicken|korma|"
    r"bolognese|pasta|penne|spaghetti|lasagna|lasagnette|casserole|kiusaus|laatikko|"
    r"stew|pata|käristys|wok|noodles?|pyttipannu|bao\s+buns?|pulled\s+pork|nyhtöpossu|"
    r"pâté|maksapasteija|orange\s+chicken|creamy\s+orange|cashew\s+chicken|"
    r"salad|salaat\w*|gravlax|graavi\w*|cold-smoked|kylmäsavu\w*|herring\s+with|"
    r"bouillabaisse|bruschet\w*|cookies?|gingerbread|mulled|pastries|kahvi|glögi|cheese\s+selection"
    r")\b",
    re.IGNORECASE,
)


def _strip_carrots(text: str) -> str:
    return _CARROT_RE.sub(" ", text or "")


def extract_portion_info(
    title_en: str,
    title_fi: str,
    ingredients: str = "",
    is_portion_limited: bool = False,
    is_main_course: bool = False,
) -> dict[str, Any]:
    """Extract per-person piece/fillet limits and optional per-piece gram weight."""
    combined = f"{title_en} {title_fi}"
    count_label = None
    count_value = None

    m_piece = _PIECE_COUNT_RE.search(combined)
    m_fillet = _FILLET_COUNT_RE.search(combined)

    if m_piece:
        count_value = int(m_piece.group(1))
        unit = "pc" if count_value == 1 else "pcs"
        count_label = f"{count_value} {unit} / person"
    elif m_fillet:
        count_value = int(m_fillet.group(1))
        unit = "fillet" if count_value == 1 else "fillets"
        count_label = f"{count_value} {unit} / portion"

    weight_g = None
    if ingredients:
        mw = _INGREDIENT_WEIGHT_RE.search(ingredients)
        if mw:
            weight_g = int(mw.group(1))

    if count_label and weight_g:
        count_label = f"{count_label} (~{weight_g}g each)"
    elif not count_label and is_portion_limited and is_main_course:
        count_label = "Self-serve (no piece cap)"

    return {
        "portion_limit": count_label,
        "piece_count": count_value,
        "piece_weight_g": weight_g,
    }


def detect_protein_type(
    title_en: str,
    title_fi: str,
    ingredients: str,
    pork_status: str,
    diet_codes: list[str] | None = None,
    raw_category: str = "",
) -> str:
    """Classify the primary protein / dietary type for display badges."""
    if pork_status == "confirmed":
        return "Pork"
    if pork_status == "likely":
        return "Likely Pork"

    codes = {c.strip().lower() for c in (diet_codes or [])}
    text = f"{title_en} {title_fi} {ingredients}".strip()
    cat_low = (raw_category or "").lower()

    if "vegaani" in cat_low:
        return "Vegan"
    if "kasvis" in cat_low:
        return "Vegetarian"

    text_no_sauce = re.sub(r"\bfish\s*sauce\b|\bkalakastike\w*", " ", text, flags=re.IGNORECASE)
    title_only = f"{title_en} {title_fi}"
    if _CHICKEN_RE.search(title_only) and _BEEF_RE.search(title_only):
        return "Chicken & Beef"
    if _CHICKEN_RE.search(title_only):
        return "Chicken"
    if _BEEF_RE.search(title_only):
        return "Beef"
    if _FISH_RE.search(text_no_sauce):
        return "Fish / Seafood"
    if _CHICKEN_RE.search(text) and _BEEF_RE.search(text):
        return "Chicken & Beef"
    if _CHICKEN_RE.search(text):
        return "Chicken"
    if _BEEF_RE.search(text):
        return "Beef"
    if "veg" in codes or "vegaani" in cat_low or _VEGAN_RE.search(title_en + " " + title_fi):
        return "Vegan"
    if "kasvis" in cat_low or "veg" in cat_low or "k" in codes or _PLANT_ONLY_RE.search(title_en + " " + title_fi):
        return "Vegetarian"
    if _GENERIC_MEAT_RE.search(text):
        return "Meat (Unspecified)"
    return "Mixed / Other"


def analyze_dish(
    title_en: str,
    title_fi: str,
    allergens: str = "",
    ingredients: str = "",
    diet_codes: list[str] | None = None,
    raw_category: str = "",
    is_portion_limited: bool = False,
    is_main_course: bool = False,
    diet_icons: list[str] | None = None,
) -> dict[str, Any]:
    """Analyze a dish for pork presence, protein category, and portion limits."""
    clean_en = _strip_carrots(title_en)
    clean_fi = _strip_carrots(title_fi)
    clean_all = _strip_carrots(allergens)
    clean_ing = _strip_carrots(ingredients)

    sources = [
        ("title", f"{clean_en} {clean_fi}"),
        ("allergens", clean_all),
        ("ingredients", clean_ing),
    ]

    pork_status = "none"
    pork_reasons: list[str] = []

    # 0. Check explicit pork icons / tags from the restaurant feed (e.g., Sodexo possu.svg)
    for icon in diet_icons or []:
        if _PORK_ICON_RE.search(icon or ""):
            pork_status = "confirmed"
            if "possu.svg" in (icon or "").lower():
                pork_reasons.append("Pork icon (possu.svg) on restaurant menu")
            else:
                pork_reasons.append("Pork icon/tag on restaurant menu")
            break

    # 1. Check confirmed pork across title, allergens, and ingredients
    for src_name, src_text in sources:
        if not src_text.strip():
            continue
        m_en = _CONFIRMED_EN_RE.search(src_text)
        m_fi = _CONFIRMED_FI_RE.search(src_text)
        m_sk = _SIKA_COMPOUND_RE.search(src_text)
        match = m_en or m_fi or m_sk
        if match:
            pork_status = "confirmed"
            kw = match.group(0).strip()
            if src_name == "title":
                if kw.lower() == "carbonara":
                    pork_reasons.append("Carbonara (traditional pork/bacon dish)")
                else:
                    pork_reasons.append(f"'{kw}' in dish title")
            elif src_name == "allergens":
                pork_reasons.append(f"'{kw}' in allergens")
            else:
                pork_reasons.append(f"'{kw}' in recipe ingredients")

    # 2. Check likely pork (sausage / traditional pea soup / pyttipannu / Christmas lunch) if not confirmed
    title_combined = f"{clean_en} {clean_fi}"
    codes = {c.strip().lower() for c in (diet_codes or [])}
    is_plant_labeled = bool(
        "veg" in codes
        or "k" in codes
        or "kasvis" in (raw_category or "").lower()
        or "vegaani" in (raw_category or "").lower()
        or _PLANT_ONLY_RE.search(title_combined)
    )
    has_other_meat_label = bool(_NON_PORK_MEAT_RE.search(title_combined))

    if pork_status == "none" and not is_plant_labeled and not has_other_meat_label:
        m_saus = _SAUSAGE_RE.search(title_combined)
        m_pea = _PEA_SOUP_RE.search(title_combined)
        m_trad = _TRADITIONAL_PORK_RE.search(title_combined)
        if m_saus:
            pork_status = "likely"
            pork_reasons.append(f"'{m_saus.group(0)}' (Finnish sausages typically contain pork)")
        elif m_trad:
            pork_status = "likely"
            pork_reasons.append(f"'{m_trad.group(0)}' (traditional Finnish pork-containing dish)")
        elif m_pea:
            if clean_ing.strip():
                pass
            else:
                pork_status = "likely"
                pork_reasons.append("Traditional Finnish pea soup (usually cooked with pork)")

    # 3. Soft warning for unspecified generic meat (does not trigger pork separation)
    if pork_status == "none" and not is_plant_labeled and not has_other_meat_label:
        m_gen = _GENERIC_MEAT_RE.search(title_combined)
        if m_gen and not clean_ing.strip():
            pork_status = "verify_meat"
            pork_reasons.append(f"Generic '{m_gen.group(0)}' (meat type not specified — verify with staff)")

    protein_type = detect_protein_type(
        title_en=title_en,
        title_fi=title_fi,
        ingredients=ingredients,
        pork_status=pork_status,
        diet_codes=diet_codes,
        raw_category=raw_category,
    )

    portion = extract_portion_info(
        title_en=title_en,
        title_fi=title_fi,
        ingredients=ingredients,
        is_portion_limited=is_portion_limited,
        is_main_course=is_main_course,
    )

    combined_dish = f"{title_en} {title_fi}"
    is_single_piece = portion.get("piece_count") == 1
    excellent_meat_choice = bool(
        is_main_course
        and protein_type not in ("Vegan", "Vegetarian")
        and not is_single_piece
        and _HIGH_MEAT_FORM_RE.search(combined_dish)
        and not _SAUCY_EXCLUDE_RE.search(combined_dish)
    )
    unclear_beef = bool(
        is_main_course
        and (
            pork_status == "verify_meat"
            or (
                protein_type == "Meat (Unspecified)"
                and pork_status == "none"
                and not re.search(r"\b(?:turkey|kalkkuna\w*|venison|deer|hirvi\w*|poro\w*|reindeer|lamb|karitsa\w*)\b", combined_dish, re.IGNORECASE)
            )
        )
    )

    return {
        "pork_status": pork_status,
        "pork_reasons": pork_reasons,
        "protein_type": protein_type,
        "excellent_meat_choice": excellent_meat_choice,
        "unclear_beef": unclear_beef,
        **portion,
    }


def _fallback_meat_score(dish: dict[str, Any]) -> int:
    score = 0
    ptype = dish.get("protein_type") or ""
    if ptype in ("Beef", "Chicken", "Chicken & Beef"):
        score += 35
    elif ptype == "Fish / Seafood":
        score += 30
    elif ptype not in ("Vegan", "Vegetarian"):
        score += 10

    if dish.get("pork_status") == "none":
        score += 20

    text = f"{dish.get('title_en') or ''} {dish.get('title_fi') or ''}"
    if not _SAUCY_EXCLUDE_RE.search(text):
        score += 15
    if re.search(r"\b(?:pasta|penne|lasagn\w*|bolognese|soup|keitto|casserole|kiusaus|laatikko|bouillabaisse|salad|glögi|cookies?|pastries)\b", text, re.I):
        score -= 25
    if dish.get("piece_count") == 1:
        score -= 15
    return score


def ensure_daily_excellent_choice(restaurants: list[dict[str, Any]], weekdays: list[str]) -> None:
    """Guarantee at least one best available EXCELLENT CHOICE per weekday if none matched strictly."""
    for day in weekdays:
        candidates: list[dict[str, Any]] = []
        has_excellent = False
        for r in restaurants:
            day_data = (r.get("days") or {}).get(day) or {}
            for d in day_data.get("dishes") or []:
                if not d.get("is_main_course"):
                    continue
                if d.get("excellent_meat_choice"):
                    has_excellent = True
                if d.get("protein_type") not in ("Vegan", "Vegetarian"):
                    candidates.append(d)

        if not has_excellent and candidates:
            best = max(candidates, key=_fallback_meat_score)
            best["excellent_meat_choice"] = True
            best["excellent_fallback"] = True
