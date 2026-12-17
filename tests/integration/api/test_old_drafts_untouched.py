"""A draft nobody edits is never changed by the cut fixes (planning/cut_fix.py).

The cut fixes (windows slid out of the dark and of a boundary's guard, transitions given their
footage, clips trimmed ...) run in exactly two places: the planner, when the AI writes or revises a
script, and the editor, when a person edits one (PATCH /timelines/{id}/edit), which then reports
every change. Opening, reading, listing, comparing, approving, rendering or exporting a draft - or
an edit that changes nothing - must leave its clips as they are, and an approved script is never
edited. A booby trap on every entry point of the rules turns any other caller into a failure."""

import ast
import copy
from pathlib import Path
from typing import Any

import pytest
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import RenderStatus
from vian_studio.models import Timeline
from vian_studio.planning import cut_fix, effects
from vian_studio.planning.cut_fix import load_scene_cut_facts
from vian_studio.planning.formats import FORMATS

# The only modules that call the rules: they are the two entry points (and the rules themselves).
ALLOWED_CALLERS = {
    "planning/effects.py",
    "planning/cut_fix.py",
    "planning/service.py",  # the planner: the AI writes or revises a script
    "api/routes/timelines_edit.py",  # the editor: a person edits a script (PATCH .../edit)
}
RULES = {
    "apply_house_rules",
    "fix_cuts",
    "guard_cuts",
    "slide_out_of_dark",
    "snap_cuts",
    "fit_transition_footage",
    "continuous_cuts",
    "load_scene_cut_facts",
    "scene_cut_facts",
    "shortened_timeline",
}


def test_only_the_planner_and_the_editor_call_the_cut_fix_rules() -> None:
    root = Path(effects.__file__).resolve().parents[1]
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if relative in ALLOWED_CALLERS:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            named = (isinstance(node, ast.Name) and node.id in RULES) or (
                isinstance(node, ast.Attribute) and node.attr in RULES
            )
            imported = isinstance(node, ast.ImportFrom) and any(a.name in RULES for a in node.names)
            if named or imported:
                offenders.append(f"{relative}:{node.lineno}")  # type: ignore[attr-defined]
    assert offenders == []


def _snapshot(env: ApiEnv, draft: Draft) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        return {"data": copy.deepcopy(row.data), "report": copy.deepcopy(row.validation_report)}


def _clips(snapshot: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [
        (
            c["scene_id"],
            c["source_in_ms"],
            c["source_out_ms"],
            c["transition_out"],
            c["timeline_in_ms"],
        )
        for c in snapshot["data"]["tracks"]["video"]
    ]


@pytest.fixture
def trap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every way into the rules fails the test that reaches it."""

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the cut fixes ran where nobody edits a script")

    from vian_studio.api.routes import timelines_edit
    from vian_studio.planning import service

    for module, names in (
        (effects, ["apply_house_rules"]),
        (cut_fix, ["fix_cuts", "guard_cuts", "slide_out_of_dark", "load_scene_cut_facts"]),
        (service, ["apply_house_rules", "load_scene_cut_facts"]),
        (timelines_edit, ["apply_house_rules", "scene_cut_facts"]),
    ):
        for name in names:
            monkeypatch.setattr(module, name, boom)


def test_the_seeded_draft_is_one_the_rules_would_change(env: ApiEnv) -> None:
    """The clips of a seeded draft begin on the first frame of their scenes (and the scenes have a
    neighbour): the guard rule has something to say about every one of them."""
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    ids = [c.scene_id for c in draft.draft.timeline.tracks.video]
    with env.factory() as session:
        facts = load_scene_cut_facts(session, ids)
    _, fixes = effects.apply_house_rules(draft.draft.timeline, FORMATS["story"], scene_facts=facts)
    assert any(code.startswith("cut_start_guarded") for code in fixes)


def test_opening_listing_comparing_and_enqueuing_a_render_change_no_clip(
    env: ApiEnv, trap: None
) -> None:
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    before = _snapshot(env, draft)
    paths = [
        "/api/timelines",
        f"/api/timelines/{draft.timeline_id}",
        f"/api/timelines/{draft.timeline_id}/lineage",
        f"/api/timelines/{draft.timeline_id}/diff",
        f"/api/timelines/{draft.timeline_id}/ai-suggestions",
    ]
    for path in paths:
        response = env.client.get(path, headers=env.headers)
        assert response.status_code < 500, (path, response.text)
    queued = env.client.post(f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={})
    assert queued.status_code == 202, queued.text  # a render job is queued: it reads the draft
    layout = env.client.post(
        f"/api/timelines/{draft.timeline_id}/overlay-layout",
        headers=env.headers,
        json={"items": []},
    )
    assert layout.status_code < 500
    after = _snapshot(env, draft)
    assert after["data"] == before["data"]  # not one clip, text or time
    assert _clips(after) == _clips(before)


def test_editing_a_text_changes_the_text_and_no_clip(env: ApiEnv, trap: None) -> None:
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    before = _snapshot(env, draft)
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": "Bí quyết gia truyền thơm lừng cả gian bếp"},
    )
    assert res.status_code == 200, res.text
    assert _clips(_snapshot(env, draft)) == _clips(before)


def test_an_edit_that_changes_nothing_changes_no_clip_and_reports_nothing(env: ApiEnv) -> None:
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    before = _snapshot(env, draft)
    same = before["data"]["tracks"]["video"][1]["transition_out"]
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/edit",
        headers=env.headers,
        json={"ops": [{"op": "set_transition", "clip_index": 1, "transition": same}]},
    )
    assert res.status_code == 200, res.text
    assert res.json()["fixes"] == [] and res.json()["events"] == 0
    assert _snapshot(env, draft)["data"] == before["data"]


def test_an_approved_script_cannot_be_edited_so_its_clips_stay(env: ApiEnv) -> None:
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    before = _snapshot(env, draft)
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/edit",
        headers=env.headers,
        json={"ops": [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}]},
    )
    assert res.status_code == 409
    assert _snapshot(env, draft)["data"] == before["data"]


def test_a_person_edit_runs_the_rules_and_reports_every_change(env: ApiEnv) -> None:
    """The one place a stored script may move: the editor, and it says what it moved."""
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    before = _snapshot(env, draft)
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/edit",
        headers=env.headers,
        json={"ops": [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}]},
    )
    assert res.status_code == 200, res.text
    moved = [c for c in _clips(_snapshot(env, draft)) if c not in _clips(before)]
    assert moved  # the clips that began on a boundary were moved in ...
    reported = {f["code"] for f in res.json()["fixes"]}
    assert "cut_start_guarded" in reported  # ... and the report says so
