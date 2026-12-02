"""JSON-file storage: one file per enterprise in data/store/."""
from __future__ import annotations

import json
import re
import threading
import unicodedata

from .config import STORE_DIR
from .models import Enterprise

_lock = threading.Lock()

_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "№": "n", "қ": "k", "ғ": "g", "ү": "u", "ұ": "u", "ң": "n", "ө": "o", "һ": "h", "ә": "a", "і": "i",
})


def slugify(text: str) -> str:
    text = text.lower().translate(_TRANSLIT)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    for prefix in ("too-", "ip-", "ao-", "tov-"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text or "company"


def _path(enterprise_id: str):
    if not re.fullmatch(r"[a-z0-9][a-z0-9\-]{0,80}", enterprise_id):
        raise ValueError(f"Некорректный id предприятия: {enterprise_id!r}")
    return STORE_DIR / f"{enterprise_id}.json"


def list_enterprises() -> list[Enterprise]:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(STORE_DIR.glob("*.json")):
        try:
            out.append(Enterprise.model_validate_json(p.read_text(encoding="utf-8")))
        except Exception:  # a broken file must not take the portal down
            continue
    return out


def get(enterprise_id: str) -> Enterprise | None:
    try:
        p = _path(enterprise_id)
    except ValueError:
        return None
    if not p.exists():
        return None
    return Enterprise.model_validate_json(p.read_text(encoding="utf-8"))


def save(ent: Enterprise) -> Enterprise:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    p = _path(ent.id)
    data = json.dumps(ent.model_dump(mode="json"), ensure_ascii=False, indent=1)
    with _lock:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        tmp.replace(p)
    return ent


def delete(enterprise_id: str) -> bool:
    p = _path(enterprise_id)
    with _lock:
        if p.exists():
            p.unlink()
            return True
    return False


def unique_id(base: str) -> str:
    base = slugify(base)[:60]
    candidate, i = base, 2
    while get(candidate) is not None:
        candidate = f"{base}-{i}"
        i += 1
    return candidate
