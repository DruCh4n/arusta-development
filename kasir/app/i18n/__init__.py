"""Translations: app/i18n/id.json (default) and en.json. Use t('key') in templates."""
import json
from functools import lru_cache
from pathlib import Path

LANGS = ("id", "en")
DEFAULT = "id"


@lru_cache
def _table(lang: str) -> dict[str, str]:
    return json.loads((Path(__file__).parent / f"{lang}.json").read_text(encoding="utf-8"))


def t(key: str, lang: str = DEFAULT, **kw) -> str:
    s = _table(lang if lang in LANGS else DEFAULT).get(key) or _table(DEFAULT).get(key) or key
    return s.format(**kw) if kw else s
