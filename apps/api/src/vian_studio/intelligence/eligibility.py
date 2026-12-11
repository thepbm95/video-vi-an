"""The single scene-eligibility filter shared by indexing, index rebuilds and search."""

from sqlalchemy import ColumnElement, and_, func

from vian_studio.domain.enums import SourceStatus
from vian_studio.models import Scene, SourceVideo

EXCLUDED_SOURCE_STATUSES = (SourceStatus.BLOCKED, SourceStatus.FAILED)
# Sources whose analysis finished: what "Tự chọn clip" may pick and the web lists as ready.
READY_SOURCE_STATUSES = (SourceStatus.INDEXED, SourceStatus.ELIGIBLE)


def eligible_scene_clause() -> ColumnElement[bool]:
    """SQL filter for searchable scenes; the query must join `SourceVideo` to `Scene`.

    Eligible: `quality_scores.blocked` is not true, `quality_scores.superseded_by` is absent
    (keys written by media/analysis_service.py) and the source is not blocked/failed.
    """
    blocked = func.coalesce(func.json_extract(Scene.quality_scores, "$.blocked"), 0)
    superseded_by = func.json_extract(Scene.quality_scores, "$.superseded_by")
    return and_(
        blocked == 0,
        superseded_by.is_(None),
        SourceVideo.import_status.not_in(EXCLUDED_SOURCE_STATUSES),
    )
