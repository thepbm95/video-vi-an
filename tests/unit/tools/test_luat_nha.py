"""`vi-an/luat-nha.json` luôn khớp hằng số thật trong mã."""

import importlib
import json
from typing import Any

from vian_studio.config import Settings
from vian_studio.tools.import_vian_knowledge import KNOWLEDGE_FOLDER


def _value(module: str, constant: str) -> Any:
    if constant.startswith("Settings."):
        return Settings.model_fields[constant.split(".", 1)[1]].default
    value = getattr(importlib.import_module(module), constant)
    return list(value) if isinstance(value, tuple) else value


def test_every_house_rule_matches_the_constant_in_the_code() -> None:
    data = json.loads((KNOWLEDGE_FOLDER / "luat-nha.json").read_text(encoding="utf-8"))
    assert data["schema"] == 1 and len(data["rules"]) >= 20
    for rule in data["rules"]:
        assert _value(rule["module"], rule["hang_so"]) == rule["gia_tri"], rule["id"]
    ids = [rule["id"] for rule in data["rules"]]
    assert len(ids) == len(set(ids))


def test_the_readable_rule_table_lists_every_rule() -> None:
    data = json.loads((KNOWLEDGE_FOLDER / "luat-nha.json").read_text(encoding="utf-8"))
    text = (KNOWLEDGE_FOLDER / "luat-nha.md").read_text(encoding="utf-8")
    for rule in data["rules"]:
        assert rule["noi_dung"] in text and rule["hang_so"] in text
