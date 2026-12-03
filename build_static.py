"""Build a self-contained static website bundle in ./dist/ for free hosting (Netlify Drop / GitHub Pages)."""

from __future__ import annotations

import argparse
import json
import os
import shutil

from scrapers import fetch_all_menus

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DIST_DIR = os.path.join(BASE_DIR, "dist")


def build_dist(use_cache: bool = False) -> None:
    payload = fetch_all_menus(force_refresh=not use_cache)

    if os.path.exists(DIST_DIR):
        shutil.rmtree(DIST_DIR)
    os.makedirs(os.path.join(DIST_DIR, "data"), exist_ok=True)

    for fname in ("index.html", "styles.css", "app.js"):
        src = os.path.join(STATIC_DIR, fname)
        dst = os.path.join(DIST_DIR, fname)
        shutil.copy2(src, dst)

    # Disable Jekyll processing on GitHub Pages
    with open(os.path.join(DIST_DIR, ".nojekyll"), "w", encoding="utf-8") as f:
        f.write("")

    menus_path = os.path.join(DIST_DIR, "data", "menus.json")
    with open(menus_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    ok_count = sum(1 for r in payload.get("restaurants", []) if r.get("status") == "ok")
    total_dishes = sum(
        len(d.get("dishes", []))
        for r in payload.get("restaurants", [])
        for d in (r.get("days") or {}).values()
    )
    print(f"Built static site in: {DIST_DIR}")
    print(f"Restaurants OK: {ok_count}/{len(payload.get('restaurants', []))}, Dishes: {total_dishes}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build static dist/ bundle for Otaniemi Lunch Board")
    parser.add_argument("--use-cache", action="store_true", help="Reuse cached menus if fresh")
    args = parser.parse_args()
    build_dist(use_cache=args.use_cache)
