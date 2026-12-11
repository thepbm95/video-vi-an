"""The pure parts of attaching an animated scene to a shot (phase B, K4-animcover): the library
check with `attached`, and a pending shot turned into the scene made for it."""

import uuid
from datetime import UTC, datetime

from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.planning.animated_attach import (
    AnimatedAttachment,
    attach_board_shots,
    board_attachments,
    idea_attachments,
    mark_kept_scenes,
    named_shot,
    named_shots,
    pin_idea_scenes,
)
from vian_studio.planning.coverage import ShotNeed, check_coverage
from vian_studio.planning.prompts import storyboard_follow_blocks

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def hit(similarity: float = 0.6) -> SceneHit:
    return SceneHit(
        scene_id=uuid.uuid4(),
        source_video_id=uuid.uuid4(),
        start_ms=0,
        end_ms=5000,
        keyframes=[],
        transcript=None,
        score=similarity,
        similarity=similarity,
        lexical=0.0,
        quality=0.8,
        recency=0.5,
        recent_uses=0,
    )


class Search:
    def __init__(self, hits: list[SceneHit]) -> None:
        self.hits = hits
        self.queries: list[str] = []

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        self.queries.append(query)
        return self.hits


def need(index: int) -> ShotNeed:
    return ShotNeed(index=index, description=f"cảnh {index}", query=f"cảnh {index}")


def test_an_attached_shot_is_covered_by_its_own_scene_and_is_not_searched() -> None:
    card, found = uuid.uuid4(), hit()
    search = Search([found])
    result = check_coverage([need(0), need(1)], search, attached={1: card})
    assert result.ok
    by_shot = {item.shot_index: item for item in result.covered}
    assert by_shot[1].scene_id == card and by_shot[1].score == 1.0
    assert by_shot[0].scene_id == found.scene_id
    assert search.queries == ["cảnh 0"]


def test_the_attached_scene_covers_no_other_shot() -> None:
    card = hit()
    result = check_coverage([need(0), need(1)], Search([card]), attached={1: card.scene_id})
    assert [item.shot_index for item in result.missing] == [0]


def test_an_attachment_for_a_shot_the_idea_does_not_have_is_ignored() -> None:
    result = check_coverage([need(0)], Search([]), attached={5: uuid.uuid4()})
    assert not result.ok and result.covered == []


def test_nothing_attached_changes_nothing() -> None:
    found = hit()
    plain = check_coverage([need(0)], Search([found]))
    same = check_coverage([need(0)], Search([found]), attached={})
    assert plain.to_dict() == same.to_dict()


def test_a_clip_names_its_shot_only_for_an_idea_and_a_real_index() -> None:
    idea = uuid.uuid4()
    assert named_shot({"animated": {"concept_id": str(idea), "shot_index": 2}}) == (idea, 2, None)
    assert named_shot({"animated": {"concept_id": str(idea), "board_shot_index": 0}}) == (
        idea,
        None,
        0,
    )
    assert named_shot({"animated": {"concept_id": str(idea)}}) is None
    assert named_shot({"animated": {"shot_index": 1}}) is None
    assert named_shot({"animated": {"concept_id": str(idea), "shot_index": -1}}) is None
    assert named_shot({"animated": {"concept_id": str(idea), "shot_index": True}}) is None
    assert named_shot({"animated": "x"}) is None and named_shot(None) is None


def test_the_newest_scene_wins_for_a_shot() -> None:
    old, new = uuid.uuid4(), uuid.uuid4()
    found = [
        AnimatedAttachment(uuid.uuid4(), old, shot_index=1),
        AnimatedAttachment(uuid.uuid4(), new, shot_index=1, board_shot_index=2),
    ]
    assert idea_attachments(found) == {1: new}
    assert board_attachments(found) == {2: new}


def test_a_pending_shot_becomes_a_library_shot_of_the_scene_and_the_rest_stays() -> None:
    scene = uuid.uuid4()
    board = {
        "summary": "x",
        "shots": [
            {
                "role": "hook",
                "source": "library",
                "scene_id": "a",
                "content": "c",
                "duration_ms": 3000,
            },
            {
                "role": "cta",
                "source": "pending",
                "content": "Thẻ giá",
                "on_screen_text": "Giá",
                "duration_ms": 3000,
            },  # fmt: skip
        ],
    }
    changed = attach_board_shots(board, {1: scene, 0: uuid.uuid4()})
    assert changed is not None
    assert changed["shots"][0] == board["shots"][0]  # a library shot is never replaced
    assert changed["shots"][1] == {
        "role": "cta",
        "source": "library",
        "scene_id": str(scene),
        "content": "Thẻ giá",
        "on_screen_text": "Giá",
        "duration_ms": 3000,
    }
    assert board["shots"][1]["source"] == "pending"  # the input is untouched
    assert attach_board_shots(board, {}) is None
    assert attach_board_shots({"summary": "x"}, {1: scene}) is None


def test_a_clip_made_again_for_another_idea_names_every_idea() -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    meta = {
        "animated": {"concept_id": str(first), "shot_index": 2},
        "animated_for": [
            {"concept_id": str(second), "board_shot_index": 0},
            {"concept_id": str(first)},  # names no shot: nothing to attach
            "junk",
        ],
    }
    assert named_shots(meta) == [(first, 2, None), (second, None, 0)]
    assert named_shot(meta) == (first, 2, None)
    assert named_shots(None) == [] and named_shots({"animated_for": "x"}) == []


def _board(*scenes: str) -> dict[str, object]:
    return {
        "summary": "x",
        "shots": [
            {
                "role": "hook",
                "source": "library",
                "scene_id": scene,
                "keyframe_n": 2,
                "content": f"cảnh của {scene}",
                "on_screen_text": "Chữ",
                "duration_ms": 3000,
            }
            for scene in scenes
        ],
    }


def test_a_scene_made_for_an_idea_shot_is_added_at_its_relative_place() -> None:
    card = uuid.uuid4()
    changed = pin_idea_scenes(_board("a", "b", "c"), {2: card}, {2: "mặt tiền quán"}, total=3)
    assert changed is not None
    shots = changed["shots"]
    ids = [s["scene_id"] for s in shots]
    assert ids.index(str(card)) == 2 and len(ids) == 4  # 2 of 3 idea shots: two thirds in
    added = shots[2]
    assert added["content"] == "mặt tiền quán" and added["source"] == "library"
    assert "on_screen_text" not in added and added["duration_ms"] == 3000
    assert added["role"] == "hook"  # the role of the shot before it


def test_the_last_idea_shot_goes_last_and_the_first_goes_first() -> None:
    first, last = uuid.uuid4(), uuid.uuid4()
    changed = pin_idea_scenes(_board("a", "b"), {0: first, 3: last}, {}, total=4)
    assert changed is not None
    ids = [s["scene_id"] for s in changed["shots"]]
    assert ids[0] == str(first) and ids[-1] == str(last) and ids[1:3] == ["a", "b"]
    assert changed["shots"][0]["content"]  # no words given: a plain sentence, never empty


def test_a_scene_already_on_the_board_changes_nothing() -> None:
    card = uuid.uuid4()
    assert pin_idea_scenes(_board("a", str(card)), {1: card}, {}) is None
    assert pin_idea_scenes(_board("a"), {}, {}) is None


def test_a_full_board_swaps_the_scene_in_and_never_over_another_owner_scene() -> None:
    one, two = uuid.uuid4(), uuid.uuid4()
    full = _board(*[f"s{n}" for n in range(12)])
    changed = pin_idea_scenes(full, {5: one, 6: two}, {5: "mâm cơm"}, total=12, limit=12)
    assert changed is not None and len(changed["shots"]) == 12
    ids = [s["scene_id"] for s in changed["shots"]]
    assert str(one) in ids and str(two) in ids
    swapped = changed["shots"][ids.index(str(one))]
    assert swapped["content"] == "mâm cơm" and "keyframe_n" not in swapped
    assert swapped["on_screen_text"] == "Chữ" and swapped["duration_ms"] == 3000


def test_the_scenes_the_owner_made_are_marked_to_keep_for_the_script() -> None:
    card = uuid.uuid4()
    marked = mark_kept_scenes(_board("a", str(card)), {card})
    assert [s.get("keep") for s in marked["shots"]] == [None, True]
    assert mark_kept_scenes(_board("a"), set()) == _board("a")


def test_the_script_prompt_says_to_keep_marked_scenes_and_is_unchanged_without_them() -> None:
    card = uuid.uuid4()
    plain = storyboard_follow_blocks(_board("a", str(card)))
    kept = storyboard_follow_blocks(mark_kept_scenes(_board("a", str(card)), {card}))
    assert len(kept) == len(plain) + 1
    assert str(card) in "\n".join(kept) and "KHÔNG được bỏ" in "\n".join(kept)
    assert "keep" not in "\n".join(plain)
