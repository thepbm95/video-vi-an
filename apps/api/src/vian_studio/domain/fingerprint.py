"""A stable fingerprint of a stored timeline's video data (`Timeline.data`).

A render records the fingerprint of the data it was made from (`qc_report["rendered_data"]`), and
an automatic revision records the fingerprint of the version the AI was asked to fix. A change a
person makes meanwhile (PATCH overlays, PATCH edit, a 3D suggestion accepted) changes it.
"""

import hashlib
import json
from typing import Any


def timeline_fingerprint(data: Any) -> str:
    raw = json.dumps(
        data if data is not None else {},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
