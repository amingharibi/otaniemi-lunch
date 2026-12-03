"""End-to-end live verification and strict image audit for Otaniemi Lunch Buffet & Menu Board."""

from __future__ import annotations

import argparse
import sys
import urllib.request

from image_fetcher import audit_dishes_images
from scrapers import WEEKDAYS, fetch_all_menus


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--save-verified", action="store_true", help="Save verified images to verified_images.json")
    args = parser.parse_args()

    print("Fetching live menus + translating + fetching strictly verified food photos...")
    data = fetch_all_menus(force_refresh=True, save_verified=args.save_verified)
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

    # Carrot ("porkkana") false-positive checks
    tieto_mon = by_id["tietotekniikantalo"]["days"]["Monday"]
    assert not tieto_mon["summary"]["has_pork_in_mains"], f"False pork on Tietotekniikantalo Mon: {tieto_mon['summary']}"
    arvo_mon_soup = [d for d in by_id["arvo"]["days"]["Monday"]["dishes"] if "carrot" in d["title_en"].lower()]
    assert arvo_mon_soup and arvo_mon_soup[0]["pork_status"] == "none", f"False pork on Arvo carrot soup: {arvo_mon_soup}"

    # Known pork checks
    assert by_id["tietotekniikantalo"]["days"]["Wednesday"]["summary"]["has_pork_in_mains"], "Expected pork on Tietotekniikantalo Wed"
    assert by_id["tietotekniikantalo"]["days"]["Thursday"]["summary"]["has_pork_in_mains"], "Expected pork on Tietotekniikantalo Thu (Pea Soup)"
    assert by_id["arvo"]["days"]["Monday"]["summary"]["has_pork_in_mains"], "Expected pork on Arvo Mon"
    assert by_id["arvo"]["days"]["Thursday"]["summary"]["has_pork_in_mains"], "Expected pork on Arvo Thu"
    assert by_id["nova"]["days"]["Tuesday"]["summary"]["has_pork_in_mains"], "Expected pork on Nova Tue"
    assert by_id["maukas"]["days"]["Wednesday"]["summary"]["has_pork_in_mains"], "Expected pork on Maukas Wed"
    assert by_id["dylan_waves"]["days"]["Monday"]["summary"]["has_pork_in_mains"], "Expected pork on Dylan Mon (Carbonara)"
    assert by_id["dylan_waves"]["days"]["Thursday"]["summary"]["has_pork_in_mains"], "Expected pork on Dylan Thu"
    assert by_id["factory_otaniemi"]["days"]["Monday"]["summary"]["has_pork_in_mains"], "Expected pork on Factory Mon"
    assert by_id["factory_otaniemi"]["days"]["Tuesday"]["summary"]["has_pork_in_mains"], "Expected pork on Factory Tue"
    assert by_id["factory_otaniemi"]["days"]["Wednesday"]["summary"]["has_pork_in_mains"], "Expected pork on Factory Wed"
    factory_thu = by_id["factory_otaniemi"]["days"]["Thursday"]["summary"]
    assert not factory_thu["has_pork_in_mains"] and factory_thu["has_pork_anywhere"], f"Factory Thu pork split mismatch: {factory_thu}"

    # Portion count checks on Tietotekniikantalo
    tieto_all = [d for day in WEEKDAYS for d in by_id["tietotekniikantalo"]["days"][day]["dishes"]]
    limits = [d.get("portion_limit") for d in tieto_all if d.get("portion_limit")]
    assert any("2 pcs" in x for x in limits), f"Missing 2 pcs limit: {limits}"
    assert any("9 pcs" in x for x in limits), f"Missing 9 pcs limit: {limits}"
    assert any("1 fillet" in x for x in limits), f"Missing 1 fillet limit: {limits}"
    assert any("1 pc" in x for x in limits), f"Missing 1 pc limit: {limits}"

    # Hard-failing automated image quality audit
    audit = audit_dishes_images(restaurants)
    print(f"Image Audit: {audit['with_images']}/{audit['total_dishes']} ({audit['coverage']:.1%}) | Sources: {audit['source_counts']}")
    assert audit["passed"], f"Image audit failed:\n" + "\n".join(audit["issues"])

    # Verify HTTP 200 image/* response on all Thursday main course images
    thu_mains = [
        d
        for r in restaurants
        for d in r["days"]["Thursday"]["dishes"]
        if d["is_main_course"]
    ]
    print(f"\n=== THURSDAY MAINS IMAGE PROVENANCE ({len(thu_mains)} dishes) ===")
    for d in thu_mains:
        req = urllib.request.Request(d["image_url"], headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            ctype = resp.headers.get("Content-Type", "")
            assert resp.status == 200 and "image" in ctype.lower(), f"Bad image HTTP response for {d['title_en']}: {resp.status} {ctype}"
        print(f"  * {d['title_en'][:45]:45} | {d['image_source']:10} | Matched: {d.get('image_matched_title','')[:55]}")

    print("\nALL VERIFICATION & IMAGE AUDIT CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
