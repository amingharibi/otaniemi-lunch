"""Week-agnostic live verification, pork unit tests, and image audit for Otaniemi Lunch Board."""

from __future__ import annotations

import argparse
import re
import sys
import urllib.request
from datetime import datetime

from image_fetcher import audit_dishes_images
from pork_detector import analyze_dish, ensure_daily_excellent_choice
from scrapers import WEEKDAYS, fetch_all_menus
from translator import export_verified_translations


def run_pork_detector_unit_tests() -> None:
    """Verify pork detection, carrot safety, and Tietotekniikantalo piece-limit extraction."""
    # Confirmed pork
    for title_en, title_fi, ing, desc in [
        ("Pork schnitzel", "Paneroitua porsaanleikettä", "", "EN pork title"),
        ("Teriyaki Pork Wok", "Teriyaki-possuwokkia", "", "FI possu title"),
        ("Pasta carbonara", "Pasta carbonara", "", "Carbonara dish"),
        ("Traditional pea soup with smoked pork knuckle", "Perinteinen hernekeitto savupotkalla", "", "FI savupotka"),
        ("Pea Soup & PanCake", "Hernekeitto", "suomalainen porsaanliha, sika palvikuutio", "Sodexo hidden pork ingredient"),
    ]:
        res = analyze_dish(title_en, title_fi, ingredients=ing, is_main_course=True)
        assert res["pork_status"] == "confirmed", f"Expected confirmed pork for {desc}: {res}"

    # Likely pork (sausage, Pyttipannu, Traditional Christmas lunch)
    for t_en, t_fi in [
        ("Oven-baked sausage", "Uunimakkaraa"),
        ("Pyttipannu and fried eggs", "Pyttipannua ja paistettuja kananmunia"),
        ("Traditional Christmas lunch", "Perinteinen joululounas"),
    ]:
        res_lik = analyze_dish(t_en, t_fi, is_main_course=True)
        assert res_lik["pork_status"] == "likely", f"Expected likely pork for {t_en}: {res_lik}"

    # Sodexo pig icon (possu.svg) detection even when recipe ingredients say chicken/beef
    res_icon = analyze_dish(
        "Granny's MeatBalls (10pp.)",
        "Mummon Lihapyörykät (10kpl)",
        ingredients="broilerinliha, naudanliha",
        is_main_course=True,
        diet_icons=["https://www.sodexo.fi/sites/default/themes/sodexo/images/possu.svg"],
    )
    assert res_icon["pork_status"] == "confirmed", f"Expected confirmed pork via possu.svg icon: {res_icon}"
    assert any("possu.svg" in r for r in res_icon["pork_reasons"]), f"Missing icon reason: {res_icon}"

    # Carrot ("porkkana") false-positive safety
    for title_en, title_fi, ing in [
        ("Carrot and tarragon soup", "Rakuuna-porkkanakeitto", ""),
        ("Ginger carrot puree soup", "Inkivääri-porkkanasosekeittoa", ""),
        ("Bean Vegetable Lasagnette", "Lasagnettea pavuista", "porkkana suikale rpa kg"),
    ]:
        res_car = analyze_dish(title_en, title_fi, ingredients=ing, is_main_course=True)
        assert res_car["pork_status"] == "none", f"False pork on carrot dish '{title_en}': {res_car}"

    # Tietotekniikantalo portion limit extraction
    p1 = analyze_dish("Gochujang Spiced Chicken Thigh (2pp.)", "Broilerin paistileikettä (2kpl)", ingredients="broiler paistileike 75g", is_portion_limited=True, is_main_course=True)
    assert p1["portion_limit"] == "2 pcs / person (~75g each)", f"Unexpected portion: {p1}"
    p2 = analyze_dish("Norwegian Salmon Balls (9pp.)", "Lohipyörykät (9kpl)", ingredients="", is_portion_limited=True, is_main_course=True)
    assert p2["portion_limit"] == "9 pcs / person", f"Unexpected portion: {p2}"
    p3 = analyze_dish("Fish & Chips (1 file per portion)", "Fish & Chips (1 filee/annos)", ingredients="", is_portion_limited=True, is_main_course=True)
    assert p3["portion_limit"] == "1 fillet / portion", f"Unexpected portion: {p3}"
    p4 = analyze_dish("Bean Vegetable Lasagnette", "Lasagnettea", ingredients="", is_portion_limited=True, is_main_course=True)
    assert p4["portion_limit"] == "Self-serve (no piece cap)", f"Unexpected portion: {p4}"

    # High-meat "EXCELLENT CHOICE" stamp checks (solid meat vs saucy/pasta/curry/capped)
    assert analyze_dish("Beef meatballs with creamy pepper sauce", "Naudanlihapullia", is_main_course=True)["excellent_meat_choice"] is True
    assert analyze_dish("Home made beef burgers", "Talon naudanlihaburgereita", is_main_course=True)["excellent_meat_choice"] is True
    assert analyze_dish("Chicken leaf steaks with fries", "Kanan lehtipihvejä", is_main_course=True)["excellent_meat_choice"] is True
    assert analyze_dish("Kai yang prik thai dum- Roasted chicken and vegetables", "", is_main_course=True)["excellent_meat_choice"] is True
    assert analyze_dish("Nepalese Butter Chicken basmati rice", "Nepalilainen Butter Chicken", is_main_course=True)["excellent_meat_choice"] is False
    assert analyze_dish("Beef Bolognese and Parmesan", "", is_main_course=True)["excellent_meat_choice"] is False
    assert analyze_dish("Crispy Breaded Pork Cutlet (1pp.)", "Porsaanleike (1kpl)", is_portion_limited=True, is_main_course=True)["excellent_meat_choice"] is False
    assert analyze_dish("Crispy Chicken Kyiv with herb butter curry and pineapple dip rice", "", is_main_course=True)["excellent_meat_choice"] is True
    assert analyze_dish("Salmon patties", "Lohipyörykät", is_main_course=True)["excellent_meat_choice"] is True
    assert analyze_dish("Deep fried white fish with remoulade sauce", "", is_main_course=True)["excellent_meat_choice"] is True
    assert analyze_dish("Oven baked rainbow trout with dill-lemon pesto", "", is_main_course=True)["excellent_meat_choice"] is True
    assert analyze_dish("Creamy salmon soup", "Lohikeittoa", is_main_course=True)["excellent_meat_choice"] is False
    assert analyze_dish("Fish in rich coconut red curry sauce", "", is_main_course=True)["excellent_meat_choice"] is False
    assert analyze_dish("Cold-smoked salmon and potato salad", "", is_main_course=True)["excellent_meat_choice"] is False

    # Fallback check: when a day has only saucy/pasta mains, pick the best chicken/beef/fish dish
    d_pasta = {"is_main_course": True, **analyze_dish("Bacon Pasta Sauce with Penne", "", is_main_course=True), "title_en": "Bacon Pasta Sauce with Penne", "title_fi": ""}
    d_chick = {"is_main_course": True, **analyze_dish("Igor's chicken", "Igorin kanaa", is_main_course=True), "title_en": "Igor's chicken", "title_fi": "Igorin kanaa"}
    fake_rests = [{"days": {"Monday": {"dishes": [d_pasta, d_chick]}}}]
    ensure_daily_excellent_choice(fake_rests, ["Monday"])
    assert d_chick["excellent_meat_choice"] is True and d_pasta["excellent_meat_choice"] is False

    # Unclear beef ("?") checks
    assert analyze_dish("Factory meatballs in traditional brown gravy", "", is_main_course=True)["unclear_beef"] is True
    assert analyze_dish("Beef meatballs with creamy pepper sauce", "Naudanlihapullia", is_main_course=True)["unclear_beef"] is False
    assert analyze_dish("Sliced turkey liver pâté", "Kalkkunaleikkele Maksapasteija", is_main_course=True)["unclear_beef"] is False
    assert analyze_dish("Vegetarian burgers with Beyond meat patties", "Kasvisburgereita Beyond meat -pihvillä", raw_category="Veg Main", is_main_course=True)["unclear_beef"] is False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--save-verified", action="store_true", help="Save verified images to verified_images.json")
    args = parser.parse_args()

    run_pork_detector_unit_tests()
    print("Pork detector & portion-limit unit tests: PASSED")

    print("Fetching live menus + translating + fetching strictly verified food photos...")
    data = fetch_all_menus(force_refresh=True, save_verified=args.save_verified)
    if args.save_verified:
        n_trans = export_verified_translations()
        print(f"Saved {n_trans} verified translations to verified_translations.json")
    restaurants = data.get("restaurants") or []
    assert len(restaurants) == 6, f"Expected 6 restaurants, got {len(restaurants)}"

    untranslated: list[str] = []
    for r in restaurants:
        assert r["status"] == "ok", f"Restaurant {r['id']} failed: {r.get('error')}"
        for day in WEEKDAYS:
            dishes = r["days"][day]["dishes"]
            assert len(dishes) > 0, f"{r['id']} has 0 dishes on {day}"
            for d in dishes:
                t = d["title_en"].strip()
                assert t, f"Empty title_en in {r['id']} {day}"
                # Detect accidental untranslated Finnish characters (excluding culinary loanwords / Finnish brand names used in official EN menus)
                cleaned_loan = re.sub(r"\b(?:glögi|pyttipannu|härkis)\b", "", t, flags=re.IGNORECASE)
                if re.search(r"[äöå]", cleaned_loan.lower()):
                    untranslated.append(f"{r['id']} {day}: {t}")

    assert not untranslated, f"Found untranslated Finnish titles: {untranslated}"

    # Verify Tietotekniikantalo has portion_limit metadata populated on all mains
    by_id = {r["id"]: r for r in restaurants}
    tieto_mains = [
        d
        for day in WEEKDAYS
        for d in by_id["tietotekniikantalo"]["days"][day]["dishes"]
        if d["is_main_course"]
    ]
    assert tieto_mains and all(d.get("portion_limit") for d in tieto_mains), "Missing portion_limit on Tietotekniikantalo main"

    # Verify every weekday has at least one EXCELLENT CHOICE stamp
    for day in WEEKDAYS:
        ex_day = [d for r in restaurants for d in r["days"][day]["dishes"] if d.get("excellent_meat_choice")]
        assert ex_day, f"Expected at least 1 excellent_meat_choice on {day}"

    # Verify Ravintola Arvo excludes €14.90 Grill menu items
    arvo_grills = [
        d
        for day in WEEKDAYS
        for d in by_id["arvo"]["days"][day]["dishes"]
        if "grill" in (d.get("raw_category") or "").lower() or "grill" in (d.get("category") or "").lower()
    ]
    assert not arvo_grills, f"Unexpected Grill menu item(s) in Arvo: {arvo_grills}"

    # Hard-failing automated image quality audit
    audit = audit_dishes_images(restaurants)
    print(f"Image Audit: {audit['with_images']}/{audit['total_dishes']} ({audit['coverage']:.1%}) | Sources: {audit['source_counts']}")
    assert audit["passed"], f"Image audit failed:\n" + "\n".join(audit["issues"])
    assert audit["coverage"] >= 0.98, f"Expected >= 98% image coverage, got {audit['coverage']:.1%}"

    # Verify HTTP 200 image/* response on today's (or Monday's) main course images
    wd_idx = datetime.now().weekday()
    check_day = WEEKDAYS[wd_idx] if wd_idx < 5 else "Monday"
    day_mains = [
        d
        for r in restaurants
        for d in r["days"][check_day]["dishes"]
        if d["is_main_course"]
    ]
    print(f"\n=== {check_day.upper()} MAINS IMAGE PROVENANCE ({len(day_mains)} dishes, Week: {data['week_label']}) ===")
    for d in day_mains:
        req = urllib.request.Request(d["image_url"], headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            ctype = resp.headers.get("Content-Type", "")
            assert resp.status == 200 and "image" in ctype.lower(), f"Bad image HTTP response for {d['title_en']}: {resp.status} {ctype}"
        print(f"  * {d['title_en'][:45]:45} | {d['image_source']:10} | Matched: {d.get('image_matched_title','')[:55]}")

    print("\nALL VERIFICATION & IMAGE AUDIT CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
