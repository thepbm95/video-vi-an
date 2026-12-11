"""Size of the whole timeline prompt for one fixed, realistic request (planning/prompts.py).

The fixture is deterministic: 60 shortlist scenes, a 116-item menu of which 4 dishes are
named by the shortlist (`verified_dishes`), 8 negative-feedback items, 8 recent drafts with
14 scene ids each, and 24 keyframes. The length is what the model reads: the rendered
prompt plus the keyframe listing that `ClaudeCliClient.complete_json` appends.
"""

import uuid
from pathlib import Path
from typing import Any

from tests.helpers.planning import concept

from vian_studio.planning.claude_client import image_listing
from vian_studio.planning.prompts import (
    MenuEntry,
    ShortlistScene,
    TimelineRequest,
    render_timeline_prompt,
)
from vian_studio.planning.schemas import ConceptDraft

SCENES = 60
MENU = 116
KEYFRAMES = 24
DISHES_NAMED = (0, 1, 2, 3)  # menu indexes of the 4 dishes the shortlist names


def _id(kind: str, index: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"vian-budget-{kind}-{index}"))


def _menu() -> tuple[MenuEntry, ...]:
    return tuple(
        MenuEntry(
            id=_id("menu", index),
            name=f"Món ăn số {index:03d} kiểu Vị An",
            aliases=(f"Món {index:03d}", f"Phần {index:03d} nhà làm"),
        )
        for index in range(MENU)
    )


def _shortlist(menu: tuple[MenuEntry, ...]) -> tuple[ShortlistScene, ...]:
    scenes: list[ShortlistScene] = []
    for index in range(SCENES):
        dish = None
        if index % 10 == 0 and index // 10 < len(DISHES_NAMED):
            dish = menu[DISHES_NAMED[index // 10]].name
        transcript = (
            f"Lời cảnh {index}: múc canh nóng, thơm mùi rau răm. {dish} đây."
            if dish
            else (f"Lời cảnh {index}: múc canh nóng, thơm mùi rau răm." if index % 3 == 0 else None)
        )
        scenes.append(
            ShortlistScene(
                scene_id=_id("scene", index),
                source_video_id=_id("video", index % 6),
                start_ms=index * 6000,
                end_ms=index * 6000 + 3000 + (index % 4) * 1000,
                score=round(0.5 + index / 200, 3),
                transcript=transcript,
                ocr_text=f"Chữ {index}" if index % 7 == 0 else None,
                tags=("canh", "nong", "bep") if index % 2 else ("mam", "com"),
                quality=0.6 + (index % 5) / 10,
                recent_uses=index % 3,
                planned_uses=1 if index % 4 == 0 else 0,
                previously_rejected=index in (3, 9),
                keyframe=Path("data") / "scenes" / _id("scene", index) / "keyframe_01.webp",
                owner_notes=("không phải món Cá kho tộ",) if index == 2 else (),
                verified_dishes=(dish,) if dish else (),
            )
        )
    return tuple(scenes)


def _negative_feedback(shortlist: tuple[ShortlistScene, ...]) -> tuple[dict[str, Any], ...]:
    scene_ids = [scene.scene_id for scene in shortlist]
    items: list[dict[str, Any]] = []
    for index in range(4):
        items.append(
            {
                "kind": "rejected_render",
                "render_id": _id("render", index),
                "title": f"Video bị từ chối số {index}",
                "hook": f"Hook bị chê số {index}: thịt kho nhìn chưa đẹp",
                "notes": "Chữ che món, cắt quá nhanh ở đoạn đầu",
                "scene_ids": scene_ids[index * 5 : index * 5 + 5],
            }
        )
    for index in range(2):
        items.append(
            {
                "kind": "revision_requested",
                "render_id": _id("revision", index),
                "title": f"Video cần sửa số {index}",
                "hook": f"Hook cần sửa số {index}",
                "notes": "Khi quay sang bún thì có chữ",
                "scene_ids": scene_ids[30 + index * 4 : 34 + index * 4],
            }
        )
    for index in range(2):
        items.append(
            {
                "kind": "owner_feedback",
                "feedback_kind": "wrong_dish",
                "reason": "Gọi tên món sai theo chữ trên màn hình",
                "scenes": [
                    {
                        "scene_id": scene_ids[index * 3],
                        "wrong_dish": "Cá kho tộ",
                        "right_dish": "Thịt kho tàu",
                    }
                ],
            }
        )
    return tuple(items)


def _recent_timelines(shortlist: tuple[ShortlistScene, ...]) -> tuple[dict[str, Any], ...]:
    in_shortlist = [scene.scene_id for scene in shortlist]
    items: list[dict[str, Any]] = []
    for index in range(8):
        shared = in_shortlist[index * 3 : index * 3 + 7]
        library = [_id("library", index * 7 + n) for n in range(7)]
        items.append(
            {
                "format": "story",
                "hook": f"Kịch bản gần đây số {index}: nồi canh còn sôi",
                "beats": ["hook", "preparation", "food", "food", "experience", "interaction"],
                "scene_ids": shared + library,
            }
        )
    return tuple(items)


def fixed_request() -> TimelineRequest:
    menu = _menu()
    shortlist = _shortlist(menu)
    return TimelineRequest(
        concept_id=_id("concept", 1),
        concept=ConceptDraft.model_validate(concept("food_craving")),
        shortlist=shortlist,
        voiceover_allowed=False,
        menu=menu,
        negative_feedback=_negative_feedback(shortlist),
        images=tuple((scene.scene_id, scene.keyframe) for scene in shortlist[:KEYFRAMES]),
        recent_timelines=_recent_timelines(shortlist),
        video_format="story",
    )


def whole_prompt_length(request: TimelineRequest, *, compact: bool = False) -> int:
    """The user prompt plus the keyframe listing `complete_json` appends: the same header and
    the same `image_listing` the client uses, with fixed copy paths."""
    prompt = render_timeline_prompt(request, compact=compact)
    if not request.images:
        return len(prompt)
    copies = [Path("vian-claude-fixed") / f"keyframe_{n:02d}.jpg" for n in range(1, KEYFRAMES + 1)]
    scenes = tuple(scene_id for scene_id, _ in request.images)
    header = "\n\nẢnh keyframe (đọc bằng công cụ Read, theo số thứ tự):\n"
    return len(prompt) + len(header) + len(image_listing(copies, scenes))


# Budget: 36,198 characters, the length of this fixed request after Đợt A (measured 2026-11-11
# at the last Đợt A commit: 61,015 before), plus 5 % = 38,007.9, rounded up. Raise it only with
# the manager's approval.
# Đợt 4 (timeline-v18, 2026-12-10): 18 new effect lines and mood rules; the budget is NOT raised:
# the lines were cut to fit (36,953 before the rewrite, 38,004 after; compact 37,992).
TIMELINE_PROMPT_BUDGET = 38_008


def test_the_whole_timeline_prompt_stays_within_budget() -> None:
    length = whole_prompt_length(fixed_request())
    assert length <= TIMELINE_PROMPT_BUDGET, length


def test_the_compact_timeline_prompt_stays_within_budget_and_is_not_longer() -> None:
    """With settings.planning_compact_answer on, the prompt is as short or shorter."""
    request = fixed_request()
    compact = whole_prompt_length(request, compact=True)
    assert compact <= TIMELINE_PROMPT_BUDGET, compact
    assert compact <= whole_prompt_length(request)
