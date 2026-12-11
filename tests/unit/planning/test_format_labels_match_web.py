"""Staff read the same format names and descriptions on the web as the planner uses."""

import re
from pathlib import Path

from vian_studio.planning.formats import FORMAT_KEYS, FORMATS

LABELS = Path(__file__).resolve().parents[3] / "apps" / "web" / "src" / "lib" / "labels.ts"


def block(text: str, name: str) -> str:
    match = re.search(rf"export const {name}[^=]*= \{{(?P<body>.*?)\n\}};", text, re.S)
    assert match, f"{name} not found in labels.ts"
    return match.group("body")


def test_web_names_and_descriptions_match_the_catalog() -> None:
    text = LABELS.read_text(encoding="utf-8")
    names = block(text, "VIDEO_FORMAT_NAMES")
    descriptions = block(text, "VIDEO_FORMAT_DESCRIPTIONS")
    for key in FORMAT_KEYS:
        assert f'{key}: "{FORMATS[key].name}"' in names, key
        assert f'{key}: "{FORMATS[key].description}"' in descriptions, key
    order = re.search(r"export const VIDEO_FORMAT_ORDER[^=]*= \[(?P<body>[^\]]*)\]", text)
    assert order and re.findall(r'"([a-z0-9_]+)"', order.group("body")) == list(FORMAT_KEYS)
