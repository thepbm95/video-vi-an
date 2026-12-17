"""Database seeds for the API tests (no ffmpeg, no ML)."""

import copy
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.helpers.render_seed import Library, seed_library, seed_timeline
from tests.helpers.timelines import make_draft
from tests.integration.api.conftest import ApiEnv

from vian_studio.domain.enums import RenderStatus, TimelineValidationStatus
from vian_studio.models import BrandSnapshot, RenderJob, Timeline
from vian_studio.planning.schemas import TimelineDraft


@dataclass
class Draft:
    timeline_id: uuid.UUID
    script_id: uuid.UUID
    library: Library
    draft: TimelineDraft


def _ensure_approved_menu(env: ApiEnv) -> None:
    """Reviews and renders fail closed without an approved menu: give every rig one."""
    with env.factory() as session:
        has_snapshot = session.scalars(select(BrandSnapshot.id).limit(1)).first() is not None
    if not has_snapshot:
        seed_snapshot(env.factory, [("Canh chua cá lóc", [])])


def _begin_inside_the_guard(env: ApiEnv, timeline_id: uuid.UUID) -> None:
    """Start every clip 100 ms inside its scene, as a draft planned by the cut fixes is: they keep
    a clip out of the guard of a boundary (planning/cut_fix.SCENE_CUT_GUARD_MS), so an edit of a
    draft that begins on the first frame of its scenes would have changes of that kind to report."""
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        data = copy.deepcopy(row.data)
        for clip in data["tracks"]["video"]:
            clip["source_in_ms"] += 100
            clip["source_out_ms"] += 100
        row.data = data
        session.commit()


def seed_draft(
    env: ApiEnv,
    *,
    status: TimelineValidationStatus = TimelineValidationStatus.VALID,
    claims: Callable[[Library], list[dict[str, Any]]] | None = None,
    report: dict[str, Any] | None = None,
    menu: bool = True,
    inside_guard: bool = False,
    **draft_kwargs: Any,
) -> Draft:
    if menu:
        _ensure_approved_menu(env)
    files = []
    for index in range(3):  # unique files per draft: source paths are unique in the database
        path = env.settings.data_root / "raw" / uuid.uuid4().hex[:8] / f"source{index}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files.append(path)
    library = seed_library(env.settings, env.factory, scenes=7, source_files=files)
    if claims is not None:
        draft_kwargs["claims"] = claims(library)
    draft = make_draft(library.bounds, **draft_kwargs)
    timeline_id = seed_timeline(env.factory, draft, status=status, report=report)
    if inside_guard:
        _begin_inside_the_guard(env, timeline_id)
    with env.factory() as session:
        script_id = session.scalars(
            select(Timeline.script_id).where(Timeline.id == timeline_id)
        ).one()
    return Draft(timeline_id, script_id, library, draft)


def seed_render(
    env: ApiEnv,
    timeline_id: uuid.UUID,
    status: RenderStatus = RenderStatus.AWAITING_HUMAN_REVIEW,
    *,
    with_files: bool = True,
) -> uuid.UUID:
    with env.factory() as session:
        timeline = session.get(Timeline, timeline_id)
        tdata = timeline.data if timeline and isinstance(timeline.data, dict) else {}
        rendered_text = {"hook": tdata.get("hook"), "caption": tdata.get("caption")}
        render = RenderJob(
            timeline_id=timeline_id,
            status=status,
            progress=1.0,
            output_path=None,
            qc_report={
                "warnings": ["demo warning"],
                "editorial": {"result": {"decision": "pass"}},
                "rendered_text": rendered_text,
            },
        )
        session.add(render)
        session.commit()
        render_id = render.id
    if with_files:
        directory = env.settings.data_root / "renders" / str(render_id)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "final.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42final")
        (directory / "draft.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42draft")
    return render_id


def flagged_claims(library: Library) -> list[dict[str, Any]]:
    """One brand_fact claim flagged for human review and one that is fine."""
    scene = library.scene_ids[0]
    evidence = [{"kind": "scene_text", "ref": scene}]
    return [
        {
            "text": "Mở cửa từ 10 giờ sáng",
            "kind": "brand_fact",
            "dish_name": None,
            "evidence": evidence,
            "human_review": True,
        },
        {
            "text": "Món nấu tại bếp",
            "kind": "brand_fact",
            "dish_name": None,
            "evidence": evidence,
            "human_review": False,
        },
    ]
