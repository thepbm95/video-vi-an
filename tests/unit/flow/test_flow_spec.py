"""A Google Flow work package (phase B, W1): the prompt, the cost, the agreement, the folder."""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vian_studio.config import DEFAULT_FLOW_PLACE, DEFAULT_PROJECT_NAME, Settings
from vian_studio.flow.spec import (
    BALANCE_NOTE,
    COST_CREDITS,
    COST_LABEL,
    OWNER_STEPS,
    WARNINGS,
    FlowFrame,
    FlowJob,
    FlowSpecError,
    build_flow_job,
    build_prompt,
    match_verified_dish,
    write_package,
)
from vian_studio.flow.templates import GENERAL_RULES, SITUATIONS, Situation
from vian_studio.planning.display_text import find_banned_words, technical_codes
from vian_studio.planning.schemas import CONCEPT_EXTRA_KEYS, split_concept_data

MENU = {"Bún chả": ["bun cha"], "Chả cá lăng": []}
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def frames() -> tuple[FlowFrame, FlowFrame]:
    return (
        FlowFrame(scene_id=uuid.uuid4(), keyframe=1),
        FlowFrame(scene_id=uuid.uuid4(), keyframe=2),
    )


def job(**over: object) -> FlowJob:
    start, end = frames()
    args: dict[str, object] = {
        "job_id": uuid.uuid4(),
        "concept_id": uuid.uuid4(),
        "shot_index": 1,
        "shot_description": "nồi cá kho sôi trên bếp",
        "situation": "dao_chao",
        "dish": None,
        "menu": MENU,
        "start": start,
        "end": end,
        "confirm_cost": True,
        "created_at": NOW,
        "created_by": "Nguoi dung A",
    }
    args.update(over)
    return build_flow_job(**args)  # type: ignore[arg-type]


# ---- the prompt ---------------------------------------------------------------------------------


def test_there_are_twelve_situations_with_distinct_keys() -> None:
    assert len(SITUATIONS) == 12
    assert len({s.key for s in SITUATIONS}) == 12


@pytest.mark.parametrize("situation", SITUATIONS, ids=lambda s: s.key)
def test_every_prompt_is_filled_and_starts_with_the_general_rules(situation: Situation) -> None:
    key = situation.key
    for dish in (None, "Bún chả"):
        text = build_prompt(key, dish)
        assert text.startswith(GENERAL_RULES.split("[DISH]")[0])
        assert "[" not in text and "]" not in text  # no empty slot reaches Flow
        assert f"{situation.seconds}-second" in text


def test_the_prompt_names_no_dish_unless_a_verified_one_is_given() -> None:
    for situation in SITUATIONS:
        text = build_prompt(situation.key, None)
        assert "the dish" in text or "dish" in text
        for name in MENU:
            assert name.casefold() not in text.casefold()


def test_a_verified_dish_goes_into_the_prompt_and_nothing_else_is_invented() -> None:
    text = build_prompt("khong_gian_quan", "Bún chả")
    assert "any visible Bún chả" in text
    text = build_prompt("dao_chao", "Bún chả")
    assert "view of Bún chả in the wok" in text and "Chả cá lăng" not in text


def test_a_dish_is_matched_by_name_or_alias_and_a_missing_one_is_refused() -> None:
    assert match_verified_dish("  bún  CHẢ ", MENU) == "Bún chả"
    assert match_verified_dish("bun cha", MENU) == "Bún chả"
    with pytest.raises(FlowSpecError, match="thực đơn đã xác minh"):
        match_verified_dish("Bò lúc lắc", MENU)


def test_an_unknown_situation_is_refused() -> None:
    with pytest.raises(FlowSpecError):
        build_prompt("khong_co", None)


def test_no_prompt_or_label_hardcodes_the_restaurant_name() -> None:
    # The project's name comes from the configuration (phase C: one studio, several projects).
    texts = [GENERAL_RULES]
    for situation in SITUATIONS:
        texts += [situation.prompt, situation.label, situation.use_when, situation.risk]
    for text in texts:
        assert DEFAULT_PROJECT_NAME.casefold() not in text.casefold(), text
        assert "vi an" not in text.casefold(), text


def test_the_place_slot_is_filled_from_the_configuration() -> None:
    assert DEFAULT_FLOW_PLACE == "the restaurant" == Settings.model_fields["flow_place"].default
    default = build_prompt("khong_gian_quan", None)
    assert "of the restaurant interior" in default
    other = build_prompt("khong_gian_quan", None, place="the family kitchen")
    assert "of the family kitchen interior" in other and "restaurant" not in other.split("\n\n")[1]
    made = job(situation="khong_gian_quan", place="the family kitchen")
    assert made.prompt == other


def test_the_general_rules_keep_the_light_of_the_photographs() -> None:
    assert "Keep the lighting, colors, surfaces and background consistent with the two" in (
        GENERAL_RULES
    )
    assert "only the camera and the described action move" in GENERAL_RULES
    for forced in ("warm restaurant lighting", "wooden surfaces", "yellow lamps"):
        assert forced not in GENERAL_RULES


# ---- the package --------------------------------------------------------------------------------


def test_without_the_agreement_to_the_cost_no_package_is_made() -> None:
    with pytest.raises(FlowSpecError, match="tốn 10 lượt"):
        job(confirm_cost=False)


def test_a_package_carries_the_prompt_the_cost_and_an_unknown_balance() -> None:
    made = job(dish="bun cha", situation="bay_mam")
    assert made.dish == "Bún chả"
    assert made.prompt == build_prompt("bay_mam", "Bún chả")
    assert made.cost_credits == COST_CREDITS == 10
    assert made.cost_label == COST_LABEL == "10 lượt mỗi lần tạo"
    assert made.balance == BALANCE_NOTE == "Thiếu ở nguồn"
    assert made.cost_confirmed is True and made.status == "waiting_owner"
    assert made.prompt_seconds == 7


def test_a_dish_the_menu_lacks_is_refused_and_a_blank_one_means_none() -> None:
    with pytest.raises(FlowSpecError):
        job(dish="Bò lúc lắc")
    assert job(dish="   ").dish is None


def test_the_same_picture_cannot_be_both_frames() -> None:
    start = FlowFrame(scene_id=uuid.uuid4(), keyframe=1)
    with pytest.raises(FlowSpecError, match="hai ảnh khác nhau"):
        job(start=start, end=start)
    other = start.model_copy(update={"keyframe": 2})
    assert job(start=start, end=other) is not None


def test_every_text_staff_read_is_safe_to_show() -> None:
    made = job()
    texts = [
        COST_LABEL,
        BALANCE_NOTE,
        *OWNER_STEPS,
        *WARNINGS,
        *made.owner_steps,
        *made.warnings,
        made.situation_label,
    ]
    for situation in SITUATIONS:
        texts += [situation.label, situation.use_when, situation.risk]
    for text in texts:
        assert not find_banned_words(text), text
        assert not technical_codes(text), text
        assert "[" not in text


def test_the_package_folder_holds_copies_of_the_frames_the_prompt_and_the_spec(
    tmp_path: Path,
) -> None:
    start_file = tmp_path / "a.jpg"
    end_file = tmp_path / "b.png"
    start_file.write_bytes(b"start-bytes")
    end_file.write_bytes(b"end-bytes")
    root = tmp_path / "data"
    root.mkdir()
    written = write_package(root, job(), start_file, end_file)
    folder = root / str(written.folder)
    assert (folder / "start.jpg").read_bytes() == b"start-bytes"
    assert (folder / "end.png").read_bytes() == b"end-bytes"
    assert start_file.read_bytes() == b"start-bytes" and end_file.exists()  # copied, not moved
    assert (folder / "prompt.txt").read_text(encoding="utf-8").strip() == written.prompt
    spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
    assert spec["start"]["file"] == "start.jpg" and spec["end"]["file"] == "end.png"
    assert spec["cost_credits"] == 10 and spec["balance"] == "Thiếu ở nguồn"


def test_a_failed_write_leaves_no_folder_behind(tmp_path: Path) -> None:
    start_file = tmp_path / "a.jpg"
    start_file.write_bytes(b"x")
    root = tmp_path / "data"
    root.mkdir()
    with pytest.raises(FileNotFoundError):
        write_package(root, job(), start_file, tmp_path / "missing.jpg")
    assert list((root / "flow-jobs").iterdir()) == []


def test_flow_jobs_are_an_extra_key_so_an_idea_with_packages_is_still_scripted() -> None:
    assert "flow_jobs" in CONCEPT_EXTRA_KEYS
    payload, extras = split_concept_data({"title": "Ý", "flow_jobs": [{"id": "x"}]})
    assert "flow_jobs" not in payload and extras == {"flow_jobs": [{"id": "x"}]}
