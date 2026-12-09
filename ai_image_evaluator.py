"""OpenCLIP AI Vision evaluator for verifying food photography accuracy against dish titles."""

from __future__ import annotations

import io
import os
import re
import threading
import urllib.request
from typing import Any

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

_MODEL_LOCK = threading.Lock()
_TORCH_LOCK = threading.Lock()
_IMG_LOCK = threading.Lock()
_TEXT_LOCK = threading.Lock()

_MODEL_BUNDLE: tuple[Any, Any, Any] | None = None
_MODEL_LOAD_FAILED = False
_TEXT_CACHE: dict[str, Any] = {}
_IMG_CACHE: dict[str, Any] = {}

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
}

_NEGATIVE_CONCEPTS = {
    "drink": "a glass teapot, cup of tea, chai latte, coffee mug, or beverage drink",
    "people": "people smiling, human portrait, vintage family photo, faces, or kitchen cooking class",
    "pastry": "a sweet cake, frosted pastry, puff pastry star tart, cookie, muffin, or bread roll",
    "nonfood": "an electronic gadget, video game box, anime cartoon, packaging jar, bottle, or text screenshot",
    "meal": "a delicious cooked savory meal served on a plate or in a bowl",
    "dessert": "a delicious dessert, cake, pudding, pastry, or sweet treat plated cleanly",
    "veg": "a vegetarian plant-based vegetable or tofu dish with no meat",
    "meat_fish": "steak, pork chop, bacon, sausages, meatballs, or raw salmon fish fillet",
    "chicken": "a cooked chicken curry, grilled chicken, or poultry dish",
    "beef": "a cooked beef steak, beef stir-fry, or beef meatballs dish",
    "fish": "a cooked salmon fillet, fish fillets, or seafood dish",
}


def is_ai_evaluator_available() -> bool:
    """Return True if open_clip, torch, and PIL can be imported (local AI evaluation mode)."""
    try:
        import open_clip  # noqa: F401
        import torch  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def _get_model():
    global _MODEL_BUNDLE, _MODEL_LOAD_FAILED
    if _MODEL_BUNDLE is not None:
        return _MODEL_BUNDLE
    if _MODEL_LOAD_FAILED:
        return None
    with _MODEL_LOCK:
        if _MODEL_BUNDLE is not None:
            return _MODEL_BUNDLE
        if _MODEL_LOAD_FAILED:
            return None
        try:
            import open_clip
            import torch

            torch.set_num_threads(max(2, min(8, os.cpu_count() or 4)))
            model, _, preprocess = open_clip.create_model_and_transforms(
                "ViT-B-32", pretrained="laion2b_s34b_b79k"
            )
            model.eval()
            tokenizer = open_clip.get_tokenizer("ViT-B-32")
            _MODEL_BUNDLE = (model, preprocess, tokenizer)
            return _MODEL_BUNDLE
        except Exception:
            _MODEL_LOAD_FAILED = True
            return None


def _encode_texts(texts: list[str]):
    import torch

    bundle = _get_model()
    if bundle is None:
        return None
    model, _, tokenizer = bundle

    missing = []
    with _TEXT_LOCK:
        for t in texts:
            if t not in _TEXT_CACHE:
                missing.append(t)

    if missing:
        with _TORCH_LOCK:
            with torch.no_grad():
                tokens = tokenizer(missing)
                feats = model.encode_text(tokens)
                feats = feats / feats.norm(dim=-1, keepdim=True)
        with _TEXT_LOCK:
            for t, f in zip(missing, feats):
                _TEXT_CACHE[t] = f

    with _TEXT_LOCK:
        return torch.stack([_TEXT_CACHE[t] for t in texts], dim=0)


def _encode_image_url(url: str):
    import torch
    from PIL import Image

    if not url or url.lower().endswith(".svg"):
        return None
    with _IMG_LOCK:
        if url in _IMG_CACHE:
            return _IMG_CACHE[url]

    bundle = _get_model()
    if bundle is None:
        return None
    model, preprocess, _ = bundle

    try:
        req = urllib.request.Request(url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=6) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "image" not in ctype and "octet-stream" not in ctype:
                with _IMG_LOCK:
                    _IMG_CACHE[url] = None
                return None
            raw = resp.read(5_000_000)

        img = Image.open(io.BytesIO(raw)).convert("RGB")
        # Reject tiny icons / weird banners
        w, h = img.size
        if w < 120 or h < 90:
            with _IMG_LOCK:
                _IMG_CACHE[url] = None
            return None

        tensor = preprocess(img).unsqueeze(0)
        with _TORCH_LOCK:
            with torch.no_grad():
                feat = model.encode_image(tensor)
                feat = feat / feat.norm(dim=-1, keepdim=True)
        feat_1d = feat.squeeze(0)
        with _IMG_LOCK:
            _IMG_CACHE[url] = feat_1d
        return feat_1d
    except Exception:
        with _IMG_LOCK:
            _IMG_CACHE[url] = None
        return None


def _clean_en_prompt(title_en: str) -> str:
    txt = re.sub(r"\([^)]*\)", " ", title_en or "")
    txt = re.sub(r"\b(?:G|L|M|VL|VE|VEG|VS|KA|KO|SO|PA|PÄ|SE|CONT\.?\s*NUTS)\b", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" ,;-*")
    return txt or "cooked lunch dish"


def _core_en_prompt(clean_en: str) -> str:
    core = re.split(r"\b(?:with|&|and\s+with|in\s+rich|in\s+creamy|in\s+traditional)\b|,", clean_en, maxsplit=1, flags=re.IGNORECASE)[0]
    core = re.sub(r"\s+", " ", core).strip(" ,;-*")
    return core or clean_en


def evaluate_candidates_with_ai(
    candidates: list[dict],
    title_en: str,
    title_fi: str = "",
    category: str = "",
    protein_type: str = "",
    is_main_course: bool = True,
) -> list[dict]:
    """Score, filter, and re-rank candidate photos using OpenCLIP vision-language similarity."""
    if not candidates or _get_model() is None:
        return candidates

    clean_en = _clean_en_prompt(title_en)
    core_en = _core_en_prompt(clean_en)
    low_dish = f"{clean_en} {title_fi} {category}".lower()
    cat_low = (category or "").lower()
    is_dessert = "dessert" in cat_low or any(
        w in low_dish for w in ("cake", "pie", "mousse", "pancake", "quark", "pastry", "ice cream", "smoothie", "cookie", "tart", "kakku", "rahka", "piirakka", "joulutorttu", "pannukakku")
    )
    is_drink = any(w in low_dish for w in ("glögi", "mulled", "coffee", "tea", "smoothie", "kahvi"))
    is_veg = protein_type in ("Vegan", "Vegetarian")
    is_chicken = "chicken" in protein_type.lower()
    is_beef = "beef" in protein_type.lower()
    is_fish = "fish" in protein_type.lower() or "seafood" in protein_type.lower()

    prompt_keys = ["meal", "dessert", "drink", "people", "pastry", "nonfood", "veg", "meat_fish", "chicken", "beef", "fish"]
    prompt_texts = [
        _NEGATIVE_CONCEPTS[k] for k in prompt_keys
    ] + [
        f"a close-up food photograph of {clean_en}",
        f"a close-up food photograph of {core_en}",
    ]
    text_embs = _encode_texts(prompt_texts)
    if text_embs is None:
        return candidates

    idx_map = {k: i for i, k in enumerate(prompt_keys)}
    dish_idx_1 = len(prompt_keys)
    dish_idx_2 = len(prompt_keys) + 1

    approved: list[tuple[float, dict]] = []
    fallback_best: tuple[float, dict] | None = None

    for cand in candidates:
        u = cand.get("url") or ""
        img_emb = _encode_image_url(u)
        if img_emb is None:
            continue

        sims = (img_emb @ text_embs.T).tolist()
        s_food = sims[idx_map["dessert" if is_dessert else "meal"]]
        s_drink = sims[idx_map["drink"]]
        s_people = sims[idx_map["people"]]
        s_pastry = sims[idx_map["pastry"]]
        s_nonfood = sims[idx_map["nonfood"]]
        s_dish = max(sims[dish_idx_1], sims[dish_idx_2])
        dish_avg = (sims[dish_idx_1] + sims[dish_idx_2]) * 0.5

        reject_reason = ""
        if s_people > s_food + 0.015:
            reject_reason = "people/portrait detected"
        elif s_nonfood > s_food + 0.01:
            reject_reason = "non-food object/package detected"
        elif not is_drink and s_drink > s_food + 0.005:
            reject_reason = "tea/coffee/drink detected instead of food"
        elif not is_dessert and is_main_course and not any(w in low_dish for w in ("bread", "bun", "bao", "pancake", "roll", "burger")) and s_pastry > sims[idx_map["meal"]] + 0.025:
            reject_reason = "sweet cake/pastry detected on savory main"
        elif is_veg and sims[idx_map["meat_fish"]] > sims[idx_map["veg"]] + 0.04:
            reject_reason = "meat/fish appearance on veg dish"
        elif (is_chicken or is_beef) and not is_fish:
            if sims[idx_map["fish"]] > max(sims[idx_map["chicken"]], sims[idx_map["beef"]]) + 0.03:
                reject_reason = "fish appearance on chicken/beef dish"
        elif is_fish and not is_chicken and not is_beef:
            if max(sims[idx_map["chicken"]], sims[idx_map["beef"]]) > sims[idx_map["fish"]] + 0.03:
                reject_reason = "chicken/meat appearance on fish dish"

        purity_margin = s_food - max(s_people, s_nonfood, s_drink if not is_drink else -1.0)
        text_bonus = min(cand.get("_text_score", 0.0), 18.0) * 0.35
        total_score = dish_avg * 100.0 + purity_margin * 40.0 + text_bonus

        enriched = dict(cand)
        enriched["ai_score"] = round(float(total_score), 2)
        enriched["ai_dish_sim"] = round(float(s_dish), 3)
        enriched["ai_verdict"] = "rejected: " + reject_reason if reject_reason else "ok"

        if fallback_best is None or total_score > fallback_best[0]:
            fallback_best = (total_score, enriched)

        if not reject_reason and s_dish >= 0.18:
            approved.append((total_score, enriched))

    approved.sort(key=lambda x: x[0], reverse=True)
    if approved:
        return [x[1] for x in approved]
    if fallback_best and fallback_best[1].get("ai_verdict") == "ok":
        return [fallback_best[1]]
    return []
