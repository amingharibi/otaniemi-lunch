"""Build a self-contained static website bundle in ./dist/ for free hosting (Netlify Drop / GitHub Pages)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

from image_fetcher import audit_dishes_images
from scrapers import fetch_all_menus

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DIST_DIR = os.path.join(BASE_DIR, "dist")


def build_dist(use_cache: bool = False, save_verified: bool = False) -> None:
    print("Scraping live menus & enriching food photos...", flush=True)
    payload = fetch_all_menus(force_refresh=not use_cache, save_verified=save_verified)
    audit = audit_dishes_images(payload.get("restaurants") or [])
    print(
        f"Image Audit: {audit['with_images']}/{audit['total_dishes']} ({audit['coverage']:.1%}), "
        f"sources={audit['source_counts']}",
        flush=True,
    )
    for w in audit.get("warnings", []):
        print("AUDIT WARNING:", w)
    if not audit["passed"]:
        for iss in audit["issues"]:
            print("AUDIT ERROR:", iss, file=sys.stderr)
        raise SystemExit(1)

    if os.path.exists(DIST_DIR):
        shutil.rmtree(DIST_DIR)
    os.makedirs(os.path.join(DIST_DIR, "data"), exist_ok=True)

    import time as _time
    ver = int(_time.time())
    for fname in ("index.html", "styles.css", "app.js"):
        src = os.path.join(STATIC_DIR, fname)
        dst = os.path.join(DIST_DIR, fname)
        if fname == "index.html":
            with open(src, "r", encoding="utf-8") as rf:
                html_txt = rf.read()
            html_txt = html_txt.replace("./styles.css?v=2", f"./styles.css?v={ver}")
            html_txt = html_txt.replace("./app.js?v=2", f"./app.js?v={ver}")
            with open(dst, "w", encoding="utf-8") as wf:
                wf.write(html_txt)
        else:
            shutil.copy2(src, dst)

    with open(os.path.join(DIST_DIR, ".nojekyll"), "w", encoding="utf-8") as f:
        f.write("")

    # Direct clean subpath (/week) redirecting to Full Week Overview (#week)
    week_dir = os.path.join(DIST_DIR, "week")
    os.makedirs(week_dir, exist_ok=True)
    with open(os.path.join(week_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(
            '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8" />'
            '<title>Otaniemi Lunch — Full Week Overview</title>'
            '<meta http-equiv="refresh" content="0; url=../#week" />'
            '<script>window.location.replace("../#week");</script>'
            "</head><body><p>Redirecting to <a href=\"../#week\">Full Week Overview</a>...</p></body></html>\n"
        )

    menus_path = os.path.join(DIST_DIR, "data", "menus.json")
    with open(menus_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    ok_count = sum(1 for r in payload.get("restaurants", []) if r.get("status") == "ok")
    print(f"Built static site in: {DIST_DIR}")
    print(f"Restaurants OK: {ok_count}/{len(payload.get('restaurants', []))}, Dishes: {audit['total_dishes']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build static dist/ bundle for Otaniemi Lunch Board")
    parser.add_argument("--use-cache", action="store_true", help="Reuse cached menus if fresh")
    parser.add_argument("--save-verified", action="store_true", help="Persist verified dish images to verified_images.json")
    args = parser.parse_args()
    build_dist(use_cache=args.use_cache, save_verified=args.save_verified)
