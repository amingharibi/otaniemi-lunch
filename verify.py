"""End-to-end live verification for Otaniemi Lunch Buffet & Menu Board."""

from __future__ import annotations

import sys
from scrapers import WEEKDAYS, fetch_all_menus


def main() -> int:
    print("Fetching live menus + translating + fetching real dish photos...")
    data = fetch_all_menus(force_refresh=True)
    restaurants = data.get("restaurants") or []
    assert len(restaurants) == 6, f"Expected 6 restaurants, got {len(restaurants)}"

    for r in restaurants:
        assert r["status"] == "ok", f"Restaurant {r['id']} failed: {r.get('error')}"
        for day in WEEKDAYS:
            dishes = r["days"][day]["dishes"]
            assert len(dishes) > 0, f"{r['id']} has 0 dishes on {day}"
            for d in dishes:
                assert d["title_en"].strip(), f"Empty title_en in {r['id']} {day}"

    by_id = {r["id"]: r for r in restaurants}

    # Check zero false positives on carrot ("porkkana") dishes
    tieto_mon = by_id["tietotekniikantalo"]["days"]["Monday"]
    assert not tieto_mon["summary"]["has_pork_in_mains"], (
        f"False pork on Tietotekniikantalo Monday: {tieto_mon['summary']}"
    )

    arvo_mon_soup = [d for d in by_id["arvo"]["days"]["Monday"]["dishes"] if "carrot" in d["title_en"].lower()]
    assert arvo_mon_soup and arvo_mon_soup[0]["pork_status"] == "none", (
        f"False pork on Arvo carrot soup: {arvo_mon_soup}"
    )

    # Check known pork dishes are flagged
    # 1. Tietotekniikantalo Wednesday (Pork Cutlet) & Thursday (Pea Soup w/ pork in Sodexo ingredients)
    assert by_id["tietotekniikantalo"]["days"]["Wednesday"]["summary"]["has_pork_in_mains"], "Expected pork on Tietotekniikantalo Wed"
    assert by_id["tietotekniikantalo"]["days"]["Thursday"]["summary"]["has_pork_in_mains"], "Expected pork on Tietotekniikantalo Thu (Pea Soup)"

    # 2. Arvo Monday (Pork minute steak) & Thursday (Pork schnitzel)
    assert by_id["arvo"]["days"]["Monday"]["summary"]["has_pork_in_mains"], "Expected pork on Arvo Mon"
    assert by_id["arvo"]["days"]["Thursday"]["summary"]["has_pork_in_mains"], "Expected pork on Arvo Thu"

    # 3. Nova Maukas Tuesday (Teriyaki pork wok)
    assert by_id["nova"]["days"]["Tuesday"]["summary"]["has_pork_in_mains"], "Expected pork on Nova Tue"

    # 4. Maukas Wednesday (Pork minute steaks)
    assert by_id["maukas"]["days"]["Wednesday"]["summary"]["has_pork_in_mains"], "Expected pork on Maukas Wed"

    # 5. Dylan Waves Monday (Carbonara) & Thursday (Pork cutlet)
    assert by_id["dylan_waves"]["days"]["Monday"]["summary"]["has_pork_in_mains"], "Expected pork on Dylan Mon (Carbonara)"
    assert by_id["dylan_waves"]["days"]["Thursday"]["summary"]["has_pork_in_mains"], "Expected pork on Dylan Thu"

    # 6. Factory Otaniemi checks
    assert by_id["factory_otaniemi"]["days"]["Monday"]["summary"]["has_pork_in_mains"], "Expected pork on Factory Mon (Pork stir-fry)"
    assert by_id["factory_otaniemi"]["days"]["Tuesday"]["summary"]["has_pork_in_mains"], "Expected pork on Factory Tue (bacon)"
    assert by_id["factory_otaniemi"]["days"]["Wednesday"]["summary"]["has_pork_in_mains"], "Expected pork on Factory Wed (Pork loin steaks)"
    factory_tue_soup = [d for d in by_id["factory_otaniemi"]["days"]["Tuesday"]["dishes"] if "carrot" in d["title_en"].lower()]
    assert factory_tue_soup and factory_tue_soup[0]["pork_status"] == "none", f"False pork on Factory carrot soup: {factory_tue_soup}"
    factory_thu = by_id["factory_otaniemi"]["days"]["Thursday"]["summary"]
    assert not factory_thu["has_pork_in_mains"], f"Expected pork-free mains on Factory Thu: {factory_thu}"
    assert factory_thu["has_pork_anywhere"], "Expected pork in Factory Thu pea soup (smoked pork knuckle)"

    # Check Tietotekniikantalo piece counts
    tieto_all_dishes = [
        d
        for day in WEEKDAYS
        for d in by_id["tietotekniikantalo"]["days"][day]["dishes"]
    ]
    limits = [d.get("portion_limit") for d in tieto_all_dishes if d.get("portion_limit")]
    assert any("2 pcs" in x for x in limits), f"Missing 2 pcs limit: {limits}"
    assert any("9 pcs" in x for x in limits), f"Missing 9 pcs limit: {limits}"
    assert any("1 fillet" in x for x in limits), f"Missing 1 fillet limit: {limits}"
    assert any("1 pc" in x for x in limits), f"Missing 1 pc limit: {limits}"

    # Check image coverage and Bing Image accuracy across all dishes
    all_dishes = [
        d
        for r in restaurants
        for day in WEEKDAYS
        for d in r["days"][day]["dishes"]
    ]
    with_images = [d for d in all_dishes if d.get("image_url")]
    bing_images = [d for d in with_images if d.get("image_source") == "Bing Images"]
    coverage = len(with_images) / len(all_dishes)
    print(f"Total dishes: {len(all_dishes)}, With real photos: {len(with_images)} ({coverage:.1%}), Bing Images: {len(bing_images)}")
    assert coverage >= 0.95, f"Image coverage too low: {coverage:.1%}"

    # Print Thursday summary (today's menu)
    print("\n=== THURSDAY SUMMARY ===")
    for r in restaurants:
        day_data = r["days"]["Thursday"]
        s = day_data["summary"]
        print(f"- {r['name']} | PorkInMains={s['has_pork_in_mains']} | Mains={s['main_count']}")
        for d in day_data["dishes"]:
            if d["is_main_course"]:
                print(
                    f"   * {d['title_en']} | Protein={d['protein_type']} | Pork={d['pork_status']} "
                    f"| Limit={d['portion_limit']} | Src={d.get('image_source')} | Query={d.get('image_query')}"
                )

    print("\nALL VERIFICATION CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
