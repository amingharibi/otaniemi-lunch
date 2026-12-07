"""Finnish-to-English culinary translator with persistent JSON disk cache."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
CACHE_PATH = os.path.join(CACHE_DIR, "translations_cache.json")
_LOCK = threading.Lock()
_NET_SEM = threading.Semaphore(2)
_CACHE: dict[str, str] | None = None

# Exact or high-value culinary phrase corrections after/before machine translation
_CULINARY_OVERRIDES: dict[str, str] = {
    "Tco Spiced Minced Meat Casserole": "Taco Spiced Minced Meat Casserole",
    "Creamy tropical fruits slad": "Creamy tropical fruit salad",
    "Blue cheese-beetrootcasserole": "Blue cheese & beetroot casserole",
    "Hernekeittoa": "Pea Soup",
    "Herkkusienikeittoa": "Champignon Mushroom Soup",
    "Bataattisosekeittoa": "Sweet Potato Puree Soup",
    "Appelsiinilla maustettua pannacottaa": "Orange-Spiced Panna Cotta",
    "Härkis-nuudeliwokkia Chilistä soijakastiketta": "Fava Bean & Noodle Wok with Chili Soy Sauce",
    "Härkis-nuudeliwokkia, Chilistä soijakastiketta": "Fava Bean & Noodle Wok with Chili Soy Sauce",
    "Broilertäytettä, Tacoja, Salsaa, Lime-jogurttikastiketta, Riisiä": "Chicken Tacos with Salsa, Lime Yogurt Sauce & Rice",
    "Päivän Salaattilautanen: Grillattua lohisalaattia ja tzatzikia": "Daily Salad: Grilled Salmon Salad with Tzatziki",
    "Karamellisoitua luomutofua": "Caramelized Organic Tofu",
    "Kanaa maapähkinäkastikkeessa": "Chicken in Peanut Sauce",
    "Chili-bataattisosekeittoa": "Chili & Sweet Potato Puree Soup",
    "Vuohenjuustosalaatti": "Goat Cheese Salad",
    "Persikkarahkaa": "Peach Quark",
    "Feta-tomaattipasta luomupapuja": "Feta & Tomato Pasta with Organic Beans",
    "Teriyaki-possuwokkia": "Teriyaki Pork Wok",
    "Kermaista sienikeittoa": "Creamy Mushroom Soup",
    "Rapu caesar salaatti": "Shrimp & Crayfish Caesar Salad",
    "Marjapiirakkaa": "Berry Pie",
    "Punajuuri-vuohenjuustopaistosta luomukikherneitä": "Beetroot & Goat Cheese Bake with Organic Chickpeas",
    "Naudanliha-bolognesea": "Beef Bolognese",
    "Kasvissosekeittoa": "Pureed Vegetable Soup",
    "Kanasalaatti": "Chicken Salad",
    "Glögimoussea": "Mulled Spice (Glögi) Mousse",
    "Luomulinssimuhennosta mintturaita": "Organic Lentil Stew with Mint Raita",
    "Kanaa hapanimeläkastikkeessa": "Chicken in Sweet & Sour Sauce",
    "Luomuhernekeittoa possun & pekonin kera": "Organic Pea Soup with Pork & Bacon",
    "Luomuhernekeitto porkkanan & luomutofun kera": "Organic Pea Soup with Carrot & Organic Tofu",
    "Halloumsalaatti": "Halloumi Salad",
    "Luomupannukakut, hillo & kermavaahto": "Organic Pancakes with Jam & Whipped Cream",
    "Kasviskebab": "Veggie Kebab",
    "Lasagnea": "Lasagna",
    "Koskenlaskija makkarakeittoa": "Koskenlaskija Cheese Sausage Soup",
    "Tonnikalasalaatti": "Tuna Salad",
    "Puolukkajuustokakkua": "Lingonberry Cheesecake",
    "Pähkinäistä qourn-kasviswokkia": "Nutty Quorn & Vegetable Wok",
    "Marry Me Chicken – kanaa parmesankastikkeessa": "Marry Me Chicken in Parmesan Sauce",
    "Porkkana-inkiväärisosekeittoa": "Carrot & Ginger Puree Soup",
    "Chorizo-nachosalaatti": "Chorizo Nacho Salad",
    "Raparperi-karviaispaistosta ja vaniljakastiketta": "Rhubarb & Gooseberry Crumble with Vanilla Sauce",
    "Maukkaan falafelpullia ja sitruuna-basilika -majoneesia": "House Falafel Balls with Lemon-Basil Mayonnaise",
    "Pasta Bolognese": "Pasta Bolognese",
    "Simpukkakeittoa": "Mussel Soup",
    "Tandorkanasalaatti": "Tandoori Chicken Salad",
    "Mustikkamurujuustokakkua": "Blueberry Crumble Cheesecake",
    "Luomulinssejä ja kukkakaalia intialaisittain": "Indian-Style Organic Lentils & Cauliflower",
    "Possun lehtipihvejä, ranskalaisia ja maustevoita": "Pork Minute Steaks with French Fries & Herb Butter",
    "Kurpitsasosekeittoa": "Pumpkin Puree Soup",
    "Mariannemoussea": "Mint-Chocolate (Marianne) Mousse",
    "Gruusialaista kaalilaatikkoa belugalinsseillä, puolukkaa": "Georgian Cabbage Casserole with Beluga Lentils & Lingonberries",
    "Maukkaan kanapullia kermaisessa currykastikkeessa": "House Chicken Meatballs in Creamy Curry Sauce",
    "Luomuhernekeittoa possun&pekonin kera": "Organic Pea Soup with Pork & Bacon",
    "Luomuhernekeittoa porkkanan&luomutofun kera": "Organic Pea Soup with Carrot & Organic Tofu",
    "TexMex salaatti naudan jauhelihalla": "Tex-Mex Salad with Minced Beef",
    "Luomupannukakkua, hilloa ja kermavaahtoa": "Organic Pancake with Jam & Whipped Cream",
    "Vegepyttipannua ja paistettua kanamunaa": "Veggie Pyttipannu Hash with Fried Egg",
    "Lämminsavulohilasagnea": "Hot-Smoked Salmon Lasagna",
    "Intialaista luomulinssikeittoa": "Indian Organic Lentil Soup",
    "Halloumjuustosalaatti": "Halloumi Cheese Salad",
    "Porkkanakakkurahkapiirakkaa": "Carrot Cake Quark Pie",
}


def _load_cache() -> dict[str, str]:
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


def clean_english_typos(text: str) -> str:
    """Fix minor known Sodexo/Dylan English typos and zero-width characters."""
    t = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    if t in _CULINARY_OVERRIDES:
        return _CULINARY_OVERRIDES[t]
    t = re.sub(r"\bTco\b", "Taco", t)
    t = re.sub(r"\bslad\b", "salad", t, flags=re.IGNORECASE)
    t = re.sub(r"\bbeetrootcasserole\b", "beetroot casserole", t, flags=re.IGNORECASE)
    t = re.sub(r"\bpotatotes\b", "potatoes", t, flags=re.IGNORECASE)
    t = re.sub(r"\bHärkis\b", "Fava bean protein (Harkis)", t, flags=re.IGNORECASE)
    return t


def translate_fi_to_en(text_fi: str) -> str:
    """Translate Finnish dish name into natural English using overrides + Google Translate GTX."""
    cleaned = re.sub(r"\s+", " ", (text_fi or "")).strip()
    if not cleaned:
        return ""

    if cleaned in _CULINARY_OVERRIDES:
        return _CULINARY_OVERRIDES[cleaned]

    with _LOCK:
        cache = _load_cache()
        if cleaned in cache:
            return cache[cleaned]

    # Pre-replace tricky Finnish brand/food nouns so GTX/MyMemory output natural English
    prep = (
        cleaned.replace("Härkistä", "Fava bean protein")
        .replace("Härkis", "Fava bean protein")
        .replace("härkis", "fava bean protein")
        .replace("Mifua", "Mifu milk protein")
        .replace("Mifu", "Mifu milk protein")
        .replace("mifua", "Mifu milk protein")
        .replace("Quornia", "Quorn")
        .replace("quornia", "Quorn")
        .replace("qourn", "Quorn")
        .replace("Koskenlaskija", "Koskenlaskija cheese")
        .replace("Tulista", "Spicy")
        .replace("tulista", "spicy")
        .replace("Saksanhirvikäristystä", "Sautéed venison")
        .replace("Salmiakkivaahtoa", "Salty licorice mousse")
        .replace("Päivän jälkiruoka", "Dessert of the day")
        .replace("Päivän Salaattilautanen:", "Daily Salad:")
        .replace("ranskankermaa", "crème fraîche")
        .replace("ranskanperunoita", "French fries")
        .replace("luomu", "organic ")
        .replace("Luomu", "Organic ")
    )

    translated = ""
    with _NET_SEM:
        time.sleep(0.15)
        for attempt in range(3):
            try:
                url = (
                    "https://translate.googleapis.com/translate_a/single"
                    f"?client=gtx&sl=fi&tl=en&dt=t&q={urllib.parse.quote(prep)}"
                )
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if isinstance(payload, list) and payload and isinstance(payload[0], list):
                    translated = "".join(seg[0] for seg in payload[0] if seg and seg[0]).strip()
                if translated:
                    break
            except Exception:
                time.sleep(0.8 + attempt)

        # Fallback translator (MyMemory) if Google is blocked/rate-limited (e.g. on GitHub Actions)
        if not translated:
            try:
                url = (
                    "https://api.mymemory.translated.net/get"
                    f"?q={urllib.parse.quote(prep)}&langpair=fi|en"
                )
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                cand = ((payload.get("responseData") or {}).get("translatedText") or "").strip()
                if cand and "MYMEMORY WARNING" not in cand.upper() and cand.lower() != prep.lower():
                    translated = cand
            except Exception:
                translated = ""

    if not translated:
        # Do NOT cache failures, so the next run retries
        return cleaned

    # Normalize capitalization cleanly
    translated = re.sub(r"\s+", " ", translated).strip()
    if translated and translated[0].islower():
        translated = translated[0].upper() + translated[1:]

    with _LOCK:
        cache = _load_cache()
        cache[cleaned] = translated
        _save_cache()

    return translated
