"""A batch rewrite keeps what the person set (phase B, K2fix-2b).

K2 found that the AI's rewrite of a batch lost the placement, rotation, look and accent of the
texts the person set, the rings and arrows of their clips and the effects of the scenes held, and
that a note at a second ("chữ mở đầu tắt sớm") was marked resolved although the house rules put the
text back. The merge is by code, after the answer; a note the rules undo stays unresolved.
"""

import copy
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, timeline_for
from tests.integration.planning.test_revise import run
from tests.integration.planning.test_revise_scene_reviews import (
    clips_of,
    first_draft,
    send_batch,
)

from vian_studio.config import Settings
from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.service import JobService
from vian_studio.models import FeedbackEvent, Timeline
from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.revise_batch import (
    WARN_CLIP_EDITS_NOT_KEPT,
    WARN_FEEDBACK_OVERRIDDEN,
    WARN_USER_TEXT_NOT_KEPT,
    BatchKeep,
    RevisionWarning,
    _match_texts,
    feedback_overridden,
    settle_batch,
)
from vian_studio.planning.schemas import TextOverlay

MOVED = {"x": 0.3, "y": 0.2, "scale": 1.2, "rotation": -8.0}
RING = {"kind": "ring", "placement": {"x": 0.5, "y": 0.6, "scale": 1.0, "rotation": 0.0}}
ARROW = {
    "kind": "arrow",
    "placement": {"x": 0.7, "y": 0.3, "scale": 1.0, "rotation": 0.0},
    "text_ref": 0,
    "target": {"x": 0.5, "y": 0.6},
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def decorate(world: World, first: Any, old: list[str]) -> None:
    """What the person did in the editor: moved, turned and styled the hook, drew a ring and an
    arrow on the third scene and gave the fourth a look."""
    with world.factory() as session:
        row = session.get(Timeline, first.id)
        assert row is not None
        data = copy.deepcopy(row.data)
        hook = data["tracks"]["text"][0]
        hook.update(placement=MOVED, look="13", accent="earth_orange", origin="user")
        clips = data["tracks"]["video"]
        assert [c["scene_id"] for c in clips] == old
        clips[2]["annotations"] = [RING, ARROW]
        clips[3]["look"] = "warm"
        clips[3]["sticker"] = "heart"
        clips[3]["placements"] = {"sticker": {"x": 0.2, "y": 0.8, "scale": 1.5, "rotation": 10.0}}
        row.data = data
        session.commit()


def stored(world: World, job: Any) -> Timeline:
    assert job.status is JobStatus.SUCCEEDED, job.last_error
    assert job.result is not None
    with world.factory() as session:
        row = session.get(Timeline, uuid.UUID(job.result["timeline_id"]))
        assert row is not None
        session.expunge(row)
        return row


def scene_clip(row: Timeline, scene: str) -> dict[str, Any]:
    return next(c for c in row.data["tracks"]["video"] if c["scene_id"] == scene)


def answer(
    *,
    hook: str | None = None,
    only_hook: bool = False,
    hook_end: int | None = None,
    hook_extra: dict[str, Any] | None = None,
    extra_texts: list[dict[str, Any]] | None = None,
    scene_order: list[str] | None = None,
) -> Any:
    """`scene_order`: these scenes first, in this order, then the rest of the shortlist."""

    def build(request: Any, **kwargs: Any) -> dict[str, Any]:
        if scene_order is not None:
            listed = [s["scene_id"] for s in block(request, "shortlist")]
            kwargs["scene_ids"] = [
                *(s for s in scene_order if s in listed),
                *(s for s in listed if s not in scene_order),
            ]
        draft = timeline_for(request, **({"hook": hook} if hook else {}), **kwargs)
        texts = draft["timeline"]["tracks"]["text"]
        if hook_end is not None:
            texts[0]["end_ms"] = hook_end
        texts[0].update(hook_extra or {})
        if only_hook:
            del texts[1:]
        texts.extend(copy.deepcopy(extra_texts or []))
        return draft

    return build


def test_a_rewrite_keeps_the_text_the_clip_drawings_and_the_held_looks(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    decorate(world, first, old)
    send_batch(world, first, {0: ("hop", None), 1: ("doi", "Cảnh này mờ")})
    client.queue(answer())

    row = stored(world, run(world, client))

    hook = row.data["tracks"]["text"][0]
    assert hook["placement"] == MOVED  # position, scale and the turn
    assert hook["look"] == "13" and hook["accent"] == "earth_orange" and hook["origin"] == "user"
    assert scene_clip(row, old[2])["annotations"] == [
        RING,
        ARROW,
    ]  # the arrow keeps its text
    held = scene_clip(row, old[3])  # a held scene keeps its effects and where they sit
    assert held["look"] == "warm" and held["sticker"] == "heart"
    assert held["placements"]["sticker"]["rotation"] == 10.0
    report = row.validation_report or {}
    assert "revision_warnings" not in report


def test_the_text_is_found_by_role_and_time_when_the_ai_wrote_it_again(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    decorate(world, first, old)
    send_batch(world, first, {0: ("hop", None)})
    client.queue(answer(hook="Một mâm cơm làm ai cũng thèm"))

    row = stored(world, run(world, client))

    hook = row.data["tracks"]["text"][0]
    assert hook["text"] == "Một mâm cơm làm ai cũng thèm"  # the AI's wording is not touched
    assert hook["placement"] == MOVED and hook["look"] == "13"
    assert scene_clip(row, old[2])["annotations"] == [RING, ARROW]


def test_a_text_the_batch_rewords_follows_the_batch_and_keeps_the_look(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    decorate(world, first, old)
    wording = "Mâm cơm làm bạn muốn tan làm"
    send_batch(
        world,
        first,
        {0: ("hop", None)},
        text_edits=[{"index": 0, "before": "x", "text": wording, "note": None}],
    )
    client.queue(answer(hook=wording))

    row = stored(world, run(world, client))

    hook = row.data["tracks"]["text"][0]
    assert hook["text"] == wording  # what the person typed
    assert hook["placement"] == MOVED and hook["look"] == "13"


def test_a_note_on_the_edit_lets_the_new_look_and_place_win(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    decorate(world, first, old)
    wording = "Mâm cơm làm bạn muốn tan làm"
    send_batch(
        world,
        first,
        {0: ("hop", None)},
        text_edits=[
            {"index": 0, "before": "x", "text": wording, "note": "Đổi kiểu chữ, đặt lên cao"}
        ],
    )
    new_place = {"x": 0.5, "y": 0.1, "scale": 1.0, "rotation": 0.0}
    client.queue(
        answer(hook=wording, hook_end=3000, hook_extra={"look": "5", "placement": new_place})
    )

    row = stored(world, run(world, client))

    hook = row.data["tracks"]["text"][0]
    assert hook["text"] == wording
    assert hook["look"] == "5" and hook["placement"] == new_place  # the note wins
    assert "accent" not in hook and "origin" not in hook  # nothing of the old style came back


def test_two_texts_with_one_role_are_not_swapped_when_the_ai_reorders_them(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    here_a = {"x": 0.2, "y": 0.5, "scale": 1.0, "rotation": 0.0}
    here_b = {"x": 0.8, "y": 0.5, "scale": 1.0, "rotation": 0.0}
    with world.factory() as session:
        row = session.get(Timeline, first.id)
        assert row is not None
        data = copy.deepcopy(row.data)
        data["tracks"]["text"] += [
            {"text": "Bước một", "start_ms": 3000, "end_ms": 4000, "style": "body"}
            | {"placement": here_a},
            {"text": "Bước hai", "start_ms": 4100, "end_ms": 5100, "style": "body"}
            | {"placement": here_b},
        ]
        data["tracks"]["video"][2]["annotations"] = [
            {**ARROW, "text_ref": 3}
        ]  # points at "Bước hai"
        row.data = data
        session.commit()
    send_batch(world, first, {0: ("hop", None)})
    swapped = [
        {"text": "Bước hai", "start_ms": 3000, "end_ms": 4000, "style": "body"},
        {"text": "Bước một", "start_ms": 4100, "end_ms": 5100, "style": "body"},
    ]
    client.queue(answer(extra_texts=swapped))

    row = stored(world, run(world, client))

    texts = row.data["tracks"]["text"]
    two = next(i for i, item in enumerate(texts) if item["text"] == "Bước hai")
    one = next(i for i, item in enumerate(texts) if item["text"] == "Bước một")
    assert texts[two]["placement"] == here_b and texts[one]["placement"] == here_a
    assert (
        scene_clip(row, old[2])["annotations"][0]["text_ref"] == two
    )  # the arrow follows its text


def test_a_scene_the_batch_replaces_is_not_given_back(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    decorate(world, first, old)
    send_batch(world, first, {2: ("doi", "Cảnh này hơi tối")})  # the scene with the drawings
    client.queue(timeline_for)

    row = stored(world, run(world, client))

    assert old[2] not in [c["scene_id"] for c in row.data["tracks"]["video"]]
    assert all("annotations" not in c for c in row.data["tracks"]["video"])
    codes = [w["code"] for w in (row.validation_report or {}).get("revision_warnings", [])]
    assert WARN_CLIP_EDITS_NOT_KEPT not in codes  # the person asked for it


def test_a_text_that_cannot_be_found_is_reported_not_dropped_silently(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    decorate(world, first, old)
    with world.factory() as session:  # the call to action was moved by the person too
        row = session.get(Timeline, first.id)
        assert row is not None
        data = copy.deepcopy(row.data)
        data["tracks"]["text"][1].update(placement=MOVED, origin="user")
        row.data = data
        session.commit()
    send_batch(world, first, {0: ("hop", None)})
    client.queue(answer(only_hook=True))  # the AI left the call to action out

    row = stored(world, run(world, client))

    assert row.data["tracks"]["text"][0]["placement"] == MOVED
    warnings = (row.validation_report or {})["revision_warnings"]
    assert [w["code"] for w in warnings] == [WARN_USER_TEXT_NOT_KEPT]
    assert "Bạn chọn món nào" in warnings[0]["message"]
    assert warnings[0]["message"] in (row.validation_report or {})["warnings"]  # staff read it
    assert is_display_safe(warnings[0]["message"])


def mark_event(world: World, first: Any, batch: str, at_ms: int) -> None:
    with world.factory() as session:
        session.add(
            FeedbackEvent(
                source="editor",
                kind="timed_note",
                timeline_id=first.id,
                clip_index=0,
                at_ms=at_ms,
                reason_text="Chữ mở đầu tắt sớm",
                actor_id="u1",
                actor_name="Nhan vien A",
                batch_id=uuid.UUID(batch),
                status="sent",
            )
        )
        session.commit()


def events_of(world: World, batch: str) -> dict[str, FeedbackEvent]:
    """The events of a batch by kind (a text edit: `text_edit:overlay:N`)."""
    with world.factory() as session:
        rows = session.query(FeedbackEvent).filter(FeedbackEvent.batch_id == uuid.UUID(batch)).all()
        for row in rows:
            session.expunge(row)
        return {f"{row.kind}:{row.target_ref}" if row.target_ref else row.kind: row for row in rows}


def test_a_note_the_house_rules_undo_is_not_resolved_and_staff_are_told(world: World) -> None:
    first, client = first_draft(world)
    marks = [{"at_ms": 2200, "clip_index": 0, "scene_id": None, "text": "Chữ mở đầu tắt sớm"}]
    batch = send_batch(world, first, {1: ("doi", "Cảnh này mờ")}, marks=marks)
    mark_event(world, first, batch, 2200)
    client.queue(answer(hook_end=2000))  # the AI turns the hook off at 2 s; the rules want 2,7 s

    job = run(world, client)
    row = stored(world, job)

    assert "text_extended:overlay_0" in (row.validation_report or {})["house_fixes"]
    assert row.data["tracks"]["text"][0]["end_ms"] == 2700  # the house rule is not changed
    warnings = (row.validation_report or {})["revision_warnings"]
    assert [(w["code"], w["at_ms"]) for w in warnings] == [(WARN_FEEDBACK_OVERRIDDEN, 2200)]
    assert warnings[0]["message"] == (
        "Góp ý lúc 2,2 giây chưa áp được: chữ phải hiện tối thiểu 2,7 giây để kịp đọc."
    )
    assert warnings[0]["message"] in (row.validation_report or {})["warnings"]
    assert is_display_safe(warnings[0]["message"])
    events = events_of(world, batch)
    assert events["timed_note"].status == "pending"  # not "resolved"
    assert events["timed_note"].result_timeline_id == row.id
    assert (events["timed_note"].after or {})["not_applied"] == WARN_FEEDBACK_OVERRIDDEN
    assert events["scene_verdict"].status == "resolved"  # the rest of the batch is done


def test_a_note_at_a_second_the_rules_did_not_touch_is_resolved(world: World) -> None:
    first, client = first_draft(world)
    marks = [{"at_ms": 5000, "clip_index": 1, "scene_id": None, "text": "Hơi tối"}]
    batch = send_batch(world, first, {1: ("doi", "Cảnh này mờ")}, marks=marks)
    mark_event(world, first, batch, 5000)
    client.queue(answer(hook_end=2000))

    row = stored(world, run(world, client))

    assert "revision_warnings" not in (row.validation_report or {})
    assert events_of(world, batch)["timed_note"].status == "resolved"


def test_a_plain_revision_still_changes_what_the_ai_wrote(world: World) -> None:
    """Only a batch merges: a reviewer's "Yêu cầu sửa" is as it was."""
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    decorate(world, first, old)
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {"pillar": "food_craving", "revision_of_timeline_id": str(first.id), "revision_depth": 1},
        dedupe_key=f"revision:{first.id}",
    )
    client.queue(timeline_for)

    row = stored(world, run(world, client))

    assert "placement" not in row.data["tracks"]["text"][0]


def test_settling_holds_back_only_the_notes_named(world: World) -> None:
    first, _ = first_draft(world)
    batch = send_batch(world, first, {1: ("doi", "x")})
    mark_event(world, first, batch, 2200)
    mark_event(world, first, batch, 9000)
    held = RevisionWarning(WARN_FEEDBACK_OVERRIDDEN, "m", at_ms=2200, event_kind="timed_note")

    moved = settle_batch(world.factory, batch, "resolved", first.id, not_applied=[held])

    assert moved == 3  # the verdict and the note at 9 s resolved, the note at 2,2 s held back
    with world.factory() as session:
        rows = session.query(FeedbackEvent).filter(FeedbackEvent.batch_id == uuid.UUID(batch))
        by_at = {row.at_ms: row.status for row in rows if row.kind == "timed_note"}
    assert by_at == {2200: "pending", 9000: "resolved"}


def test_any_house_fix_on_the_text_counts_not_only_the_length(world: World) -> None:
    first, client = first_draft(world)
    marks = [{"at_ms": 1000, "clip_index": 0, "scene_id": None, "text": "Chữ này lạ"}]
    batch = send_batch(world, first, {1: ("doi", "Cảnh này mờ")}, marks=marks)
    mark_event(world, first, batch, 1000)
    # a marker with no phrase to mark is drawn plain by the rules (marker_without_phrase)
    client.queue(answer(hook_end=3000, hook_extra={"animation": "marker"}))

    row = stored(world, run(world, client))

    assert "marker_without_phrase:overlay_0" in (row.validation_report or {})["house_fixes"]
    warnings = (row.validation_report or {})["revision_warnings"]
    assert [(w["code"], w["event_kind"]) for w in warnings] == [
        (WARN_FEEDBACK_OVERRIDDEN, "timed_note")
    ]
    assert events_of(world, batch)["timed_note"].status == "pending"


def test_an_edit_stays_resolved_when_the_rules_only_change_the_time(world: World) -> None:
    first, client = first_draft(world)
    wording = "Mâm cơm làm bạn muốn tan làm"
    batch = send_batch(
        world,
        first,
        {0: ("hop", None)},
        text_edits=[
            {"index": 0, "before": "x", "text": wording, "note": None},
            {"index": 1, "before": "y", "text": "Bạn chọn món nào nhỉ?", "note": None},
        ],
    )
    with world.factory() as session:
        for index in (0, 1):
            session.add(
                FeedbackEvent(
                    source="editor",
                    kind="text_edit",
                    timeline_id=first.id,
                    target_ref=f"overlay:{index}",
                    actor_id="u1",
                    actor_name="Nhan vien A",
                    batch_id=uuid.UUID(batch),
                    status="sent",
                )
            )
        session.commit()
    client.queue(answer(hook=wording, hook_end=2000))  # the rules lengthen the hook, not reword it

    row = stored(world, run(world, client))

    assert "text_extended:overlay_0" in (row.validation_report or {})["house_fixes"]
    events = events_of(world, batch)
    assert events["text_edit:overlay:0"].status == "resolved"  # the wording is what was asked
    assert events["text_edit:overlay:1"].status == "resolved"
    assert "revision_warnings" not in (row.validation_report or {})


def test_an_edit_is_not_resolved_when_a_rule_rewords_the_text() -> None:
    def timeline(*words: str) -> Any:
        texts = [SimpleNamespace(text=w, start_ms=0, end_ms=1000) for w in words]
        return SimpleNamespace(tracks=SimpleNamespace(text=texts))

    previous = {"tracks": {"text": [{"text": "a", "start_ms": 0, "end_ms": 1000}]}}
    keep = BatchKeep(previous, frozenset(), text_edits=((0, "Chữ mới"),))
    answer_ = timeline("Chữ mới")

    found = feedback_overridden(
        answer_, timeline("Chữ khác"), ["text_extended:overlay_0"], keep, {0: 0}
    )
    assert [(w.code, w.event_kind, w.target_ref) for w in found] == [
        (WARN_FEEDBACK_OVERRIDDEN, "text_edit", "overlay:0")
    ]
    assert found[0].message.startswith("Góp ý về chữ số 1 chưa áp được")
    assert is_display_safe(found[0].message)
    same = feedback_overridden(
        answer_, timeline("Chữ mới"), ["text_extended:overlay_0"], keep, {0: 0}
    )
    assert same == []


def test_the_text_a_note_is_about_is_the_one_showing_in_the_old_version(world: World) -> None:
    """A text the AI adds where the note was made is not what the note is about."""
    first, client = first_draft(world)
    marks = [{"at_ms": 5000, "clip_index": 1, "scene_id": None, "text": "Hơi tối"}]
    batch = send_batch(world, first, {1: ("doi", "Cảnh này mờ")}, marks=marks)
    mark_event(world, first, batch, 5000)
    short = {"text": "Bước một", "start_ms": 4500, "end_ms": 4800, "style": "body"}
    client.queue(answer(extra_texts=[short]))  # the rules lengthen it past 5 s

    row = stored(world, run(world, client))

    assert "text_extended:overlay_2" in (row.validation_report or {})["house_fixes"]
    assert "revision_warnings" not in (row.validation_report or {})
    assert events_of(world, batch)["timed_note"].status == "resolved"


def test_the_pairing_is_global_and_keeps_the_order_of_equal_texts() -> None:
    """One after the other, the first text would take the nearer new one and leave the other
    text the far one; together they keep their order."""

    def overlay(start: int) -> TextOverlay:
        return TextOverlay(text="Bước", start_ms=start, end_ms=start + 1000, style="body")

    old = [
        {"text": "Bước", "style": "body", "start_ms": 10},
        {"text": "Bước", "style": "body", "start_ms": 14},
    ]
    new = [overlay(12), overlay(0)]

    assert _match_texts(old, new, {0, 1}, {}) == {0: 1, 1: 0}
    assert _match_texts(old, new, {0}, {}) == {0: 0}  # alone, the nearer one


# ---- transitions between held scenes (K2 redo) -----------------------------------------------


def set_transitions(world: World, first: Any, **by_clip: str) -> None:
    """What the person chose between scenes (`clip_<n>=<transition>`), as stored."""
    with world.factory() as session:
        row = session.get(Timeline, first.id)
        assert row is not None
        data = copy.deepcopy(row.data)
        for key, value in by_clip.items():
            data["tracks"]["video"][int(key.removeprefix("clip_"))]["transition_out"] = value
        row.data = data
        session.commit()


def hand_event(world: World, first: Any, index: int, transition: str) -> None:
    scene = clips_of(first)[index]["scene_id"]
    with world.factory() as session:
        session.add(
            FeedbackEvent(
                source="editor",
                kind="transition_change",
                timeline_id=first.id,
                clip_index=index,
                scene_ref=scene,
                target_ref=f"transition:{index}",
                before={"transition_out": "cut"},
                after={"transition_out": transition},
                actor_id="u1",
                actor_name="Nhan vien A",
                status="applied",
            )
        )
        session.commit()


def transitions_of(row: Timeline, scenes: list[str]) -> list[str]:
    return [scene_clip(row, s).get("transition_out", "cut") for s in scenes]


def test_a_pair_of_held_scenes_keeps_its_transition_and_a_pair_with_a_changed_scene_does_not(
    world: World,
) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    set_transitions(world, first, clip_0="dissolve", clip_1="circle_open", clip_3="dissolve")
    # scene 3 is replaced: the pair 1-2 is gone; the pair 0-1 and the pair 3-4 are held scenes
    send_batch(world, first, {2: ("doi", "Cảnh này mờ")})
    client.queue(answer(scene_order=[s for i, s in enumerate(old) if i != 2]))

    row = stored(world, run(world, client))

    new = [c["scene_id"] for c in row.data["tracks"]["video"]]
    assert new[:2] == old[:2]
    assert transitions_of(row, old[:2])[0] == "dissolve"  # pair 0-1 did not change
    assert transitions_of(row, old[:2])[1] == "cut"  # the next scene of scene 1 is another one
    assert old[2] not in new


def test_the_3d_transition_follows_the_same_pair_rule(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    with world.factory() as session:
        row = session.get(Timeline, first.id)
        assert row is not None
        data = copy.deepcopy(row.data)
        for n in (0, 2):
            data["tracks"]["video"][n]["transition_3d"] = "ink-bleed"
        row.data = data
        session.commit()
    # scene 2 has only a note (not held): the pair 1-2 changes; the pair 3-4 stays held
    send_batch(world, first, {1: (None, "Hơi dài")})
    client.queue(answer(scene_order=old))

    row = stored(world, run(world, client))

    assert "transition_3d" not in scene_clip(row, old[0])  # its next scene is not held
    assert scene_clip(row, old[2]).get("transition_3d") == "ink-bleed"  # held pair 3-4


def test_a_transition_the_person_changed_stays_while_the_pair_stays(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    set_transitions(world, first, clip_0="circle_open")
    hand_event(world, first, 0, "circle_open")
    # scene 2 has only a note: it is not held, but it still follows scene 1
    send_batch(world, first, {1: (None, "Hơi dài")})
    client.queue(answer(scene_order=old))

    row = stored(world, run(world, client))

    assert transitions_of(row, old[:1]) == ["circle_open"]


def test_a_transition_the_ai_chose_next_to_a_scene_with_a_note_is_the_ais(world: World) -> None:
    first, client = first_draft(world)
    old = [clip["scene_id"] for clip in clips_of(first)]
    set_transitions(world, first, clip_0="circle_open")  # no event: not set by hand
    send_batch(world, first, {1: (None, "Hơi dài")})
    client.queue(answer(scene_order=old))

    row = stored(world, run(world, client))

    assert transitions_of(row, old[:1]) == ["cut"]
