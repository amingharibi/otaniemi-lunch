"""High-resolution Google SigLIP2-384 AI Vision evaluator for verifying food photography."""

from __future__ import annotations

import io
import os
import re
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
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
    "meal": "a close-up food photograph of a delicious cooked savory meal served on a plate or in a bowl",
    "dessert": "a close-up food photograph of a delicious dessert, cake, pudding, pastry, or sweet treat",
    "veg": "a vegetarian plant-based vegetable or tofu dish with no meat",
    "meat_fish": "steak, pork chop, bacon, sausages, meatballs, or salmon fish fillet",
    "chicken": "a cooked chicken curry, grilled chicken, or poultry dish",
    "beef": "a cooked beef steak, beef stir-fry, beef burger, or beef meatballs dish",
    "fish": "a cooked salmon fillet, crispy fried white fish fillets, or seafood dish",
    "fried_white_fish": "crispy golden breaded fried white fish fillets with tartar or remoulade sauce",
    "baked_salmon": "baked orange-pink salmon fillet in oven with herbs",
    "soup": "a bowl of watery liquid soup with spoon",
}


def is_ai_evaluator_available() -> bool:
    """Return True if open_clip, torch, transformers, and PIL are importable."""
    try:
        import open_clip  # noqa: F401
        import torch  # noqa: F401
        import transformers  # noqa: F401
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
                "ViT-B-16-SigLIP2-384", pretrained="webli"
            )
            model.eval()
            tokenizer = open_clip.get_tokenizer("ViT-B-16-SigLIP2-384")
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


def _download_image_tensor(url: str):
    from PIL import Image

    if not url or url.lower().endswith(".svg"):
        return None
    bundle = _get_model()
    if bundle is None:
        return None
    _, preprocess, _ = bundle
    try:
        req = urllib.request.Request(url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=5) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "image" not in ctype and "octet-stream" not in ctype:
                return None
            raw = resp.read(5_000_000)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = img.size
        if w < 120 or h < 90:
            return None
        return preprocess(img)
    except Exception:
        return None


def _encode_images_batch(urls: list[str]) -> dict[str, Any]:
    """Download uncached thumbnails concurrently and run batched SigLIP2 image encoding."""
    import torch

    out: dict[str, Any] = {}
    to_fetch: list[str] = []
    with _IMG_LOCK:
        for u in urls:
            if u in _IMG_CACHE:
                if _IMG_CACHE[u] is not None:
                    out[u] = _IMG_CACHE[u]
            elif u not in to_fetch:
                to_fetch.append(u)

    if not to_fetch:
        return out

    bundle = _get_model()
    if bundle is None:
        return out
    model, _, _ = bundle

    with ThreadPoolExecutor(max_workers=min(4, len(to_fetch))) as pool:
        tensors_map = dict(zip(to_fetch, pool.map(_download_image_tensor, to_fetch)))

    valid_urls = [u for u, t in tensors_map.items() if t is not None]
    invalid_urls = [u for u, t in tensors_map.items() if t is None]

    if valid_urls:
        batch = torch.stack([tensors_map[u] for u in valid_urls], dim=0)
        with _TORCH_LOCK:
            with torch.no_grad():
                feats = model.encode_image(batch)
                feats = feats / feats.norm(dim=-1, keepdim=True)
        with _IMG_LOCK:
            for u, f in zip(valid_urls, feats):
                _IMG_CACHE[u] = f
                out[u] = f
            for u in invalid_urls:
                _IMG_CACHE[u] = None
    else:
        with _IMG_LOCK:
            for u in invalid_urls:
                _IMG_CACHE[u] = None

    return out


def _encode_image_url(url: str):
    return _encode_images_batch([url]).get(url)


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
    """Score, filter, and re-rank candidate photos using 384px SigLIP2 vision-language AI."""
    import torch

    bundle = _get_model()
    if not candidates or bundle is None:
        return candidates
    model, _, _ = bundle

    clean_en = _clean_en_prompt(title_en)
    core_en = _core_en_prompt(clean_en)
    low_dish = f"{clean_en} {title_fi} {category}".lower()
    cat_low = (category or "").lower()
    is_dessert = "dessert" in cat_low or any(
        w in low_dish for w in ("cake", "pie", "mousse", "pancake", "quark", "pastry", "ice cream", "smoothie", "cookie", "tart", "kakku", "rahka", "piirakka", "joulutorttu", "pannukakku")
    )
    is_drink = any(w in low_dish for w in ("glögi", "mulled", "coffee", "tea", "smoothie", "kahvi"))
    is_soup = "soup" in cat_low or "keitto" in low_dish or "bouillabaisse" in low_dish
    is_veg = protein_type in ("Vegan", "Vegetarian")
    is_chicken = "chicken" in protein_type.lower()
    is_beef = "beef" in protein_type.lower()
    is_fish = "fish" in protein_type.lower() or "seafood" in protein_type.lower()
    is_white_fried_fish = any(w in low_dish for w in ("white fish", "turska", "fried fish", "uppopaistet"))

    prompt_keys = [
        "meal", "dessert", "drink", "people", "pastry", "nonfood",
        "veg", "meat_fish", "chicken", "beef", "fish",
        "fried_white_fish", "baked_salmon", "soup",
    ]
    prompt_texts = [_NEGATIVE_CONCEPTS[k] for k in prompt_keys] + [
        f"a close-up food photograph of {clean_en}",
        f"a close-up food photograph of {core_en}",
    ]
    text_embs = _encode_texts(prompt_texts)
    if text_embs is None:
        return candidates

    idx_map = {k: i for i, k in enumerate(prompt_keys)}
    dish_idx_1 = len(prompt_keys)
    dish_idx_2 = len(prompt_keys) + 1

    scale = model.logit_scale.exp().item() if hasattr(model, "logit_scale") else 10.0
    bias = model.logit_bias.item() if hasattr(model, "logit_bias") and model.logit_bias is not None else -10.0

    approved: list[tuple[float, dict]] = []
    fallback_best: tuple[float, dict] | None = None

    def _score_slice(cand_slice: list[dict]) -> None:
        nonlocal fallback_best
        urls = [c.get("url") or "" for c in cand_slice if c.get("url")]
        embs = _encode_images_batch(urls)
        for cand in cand_slice:
            u = cand.get("url") or ""
            img_emb = embs.get(u)
            if img_emb is None:
                continue

            cos_vals = (img_emb @ text_embs.T).tolist()
            sig_vals = torch.sigmoid(img_emb @ text_embs.T * scale + bias).tolist()

            s_food = cos_vals[idx_map["dessert" if is_dessert else "meal"]]
            s_drink = cos_vals[idx_map["drink"]]
            s_people = cos_vals[idx_map["people"]]
            s_pastry = cos_vals[idx_map["pastry"]]
            s_nonfood = cos_vals[idx_map["nonfood"]]
            cos_dish = max(cos_vals[dish_idx_1], cos_vals[dish_idx_2])
            sig_dish = max(sig_vals[dish_idx_1], sig_vals[dish_idx_2])

            reject_reason = ""
            if s_people > s_food + 0.015:
                reject_reason = "people/portrait detected"
            elif s_nonfood > s_food + 0.01:
                reject_reason = "non-food object/package detected"
            elif not is_drink and s_drink > s_food + 0.005:
                reject_reason = "tea/coffee/drink detected instead of food"
            elif not is_dessert and is_main_course and not any(w in low_dish for w in ("bread", "bun", "bao", "pancake", "roll", "burger")) and s_pastry > cos_vals[idx_map["meal"]] + 0.025:
                reject_reason = "sweet cake/pastry detected on savory main"
            elif is_veg and cos_vals[idx_map["meat_fish"]] > cos_vals[idx_map["veg"]] + 0.03:
                reject_reason = "meat/fish appearance on veg dish"
            elif (is_chicken or is_beef) and not is_fish:
                if cos_vals[idx_map["fish"]] > max(cos_vals[idx_map["chicken"]], cos_vals[idx_map["beef"]]) + 0.025:
                    reject_reason = "fish appearance on chicken/beef dish"
                elif cos_vals[idx_map["veg"]] > max(cos_vals[idx_map["chicken"]], cos_vals[idx_map["beef"]]) + 0.035:
                    reject_reason = "plant-only appearance on chicken/beef dish"
            elif is_fish and not is_chicken and not is_beef:
                if max(cos_vals[idx_map["chicken"]], cos_vals[idx_map["beef"]]) > cos_vals[idx_map["fish"]] + 0.025:
                    reject_reason = "chicken/meat appearance on fish dish"

            extra_adj = 0.0
            if is_white_fried_fish:
                extra_adj += (sig_vals[idx_map["fried_white_fish"]] - sig_vals[idx_map["baked_salmon"]]) * 35.0
            if is_main_course and not is_soup and any(w in low_dish for w in ("stew", "satay", "curry", "lentil", "wok")):
                if cos_vals[idx_map["soup"]] > cos_vals[idx_map["meal"]] + 0.02:
                    extra_adj -= 8.0

            purity_margin = s_food - max(s_people, s_nonfood, s_drink if not is_drink else -1.0)
            text_bonus = min(cand.get("_text_score", 0.0), 18.0) * 0.35
            total_score = sig_dish * 50.0 + cos_dish * 150.0 + purity_margin * 50.0 + text_bonus + extra_adj

            enriched = dict(cand)
            enriched["ai_score"] = round(float(total_score), 2)
            enriched["ai_dish_sim"] = round(float(sig_dish if sig_dish > 0.01 else cos_dish), 3)
            enriched["ai_verdict"] = "rejected: " + reject_reason if reject_reason else "ok"

            if fallback_best is None or total_score > fallback_best[0]:
                fallback_best = (total_score, enriched)

            if not reject_reason and (sig_dish >= 0.01 or cos_dish >= 0.06):
                approved.append((total_score, enriched))

    _score_slice(candidates[:4])
    if not any(x[1].get("ai_dish_sim", 0.0) >= 0.35 for x in approved) and len(candidates) > 4:
        _score_slice(candidates[4:8])

    approved.sort(key=lambda x: x[0], reverse=True)
    if approved:
        return [x[1] for x in approved]
    if fallback_best and fallback_best[1].get("ai_verdict") == "ok":
        return [fallback_best[1]]
    return []
