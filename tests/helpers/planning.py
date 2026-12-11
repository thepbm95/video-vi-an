"""Build Timeline/Concept payloads shaped like Claude's structured output (Spec §9, §10)."""

from collections.abc import Mapping, Sequence
from typing import Any

from vian_studio.planning.schemas import SceneBounds

# (beat role, duration ms) per clip; consecutive clips with the same role form one beat.
FOOD_PLAN: tuple[tuple[str, int], ...] = (
    ("hook", 2000),
    ("preparation", 4000),
    ("food", 5000),
    ("food", 5000),
    ("food", 4000),
    ("experience", 5000),
    ("interaction", 3000),
)
BRAND_PLAN: tuple[tuple[str, int], ...] = (
    ("cultural_hook", 3000),
    ("preparation", 4000),
    ("preparation", 3000),
    ("table", 5000),
    ("table", 4000),
    ("table", 5000),
    ("resolution", 4000),
)
PLANS = {"food_craving": FOOD_PLAN, "brand_story": BRAND_PLAN}
# A valid plan per video format (planning/formats.py); `role#n` labels split consecutive beats
# of the same role (top3: three `item` beats). story/space are the legacy plans above.
FORMAT_PLANS: dict[str, tuple[tuple[str, int], ...]] = {
    "story": FOOD_PLAN,
    "space": BRAND_PLAN,
    "top3": (
        ("hook", 2000),
        ("item#1", 2500),
        ("item#1", 2000),
        ("item#2", 2500),
        ("item#2", 2000),
        ("item#3", 2500),
        ("cta", 2500),
    ),
    "slow_closeup": (
        ("hook", 2000),
        ("detail", 3000),
        ("detail", 3000),
        ("detail", 3000),
        ("detail", 3000),
        ("resolution", 3000),
    ),
    "kitchen": (
        ("hook", 2000),
        ("process", 2500),
        ("process", 2500),
        ("process", 2500),
        ("food", 2500),
        ("food", 2000),
        ("interaction", 2000),
    ),
    "guest_pov": (
        ("arrival", 3000),
        ("table", 3000),
        ("food", 3000),
        ("food", 3000),
        ("reaction", 2500),
        ("interaction", 2500),
    ),
    "fast_montage": (("hook", 1000), *((("food", 1000),) * 14), ("cta", 1000)),
}
HOOKS = {
    "food_craving": "Mâm cơm này khiến bạn muốn tan làm sớm",
    "brand_story": "Người Việt có khách, mâm cơm thường đầy hơn một chút",
}


def make_bounds(
    count: int, *, start_ms: int = 10000, length_ms: int = 6000
) -> dict[str, SceneBounds]:
    return {
        f"scene-{i}": SceneBounds(start_ms, start_ms + length_ms, f"source-{i % 4}")
        for i in range(1, count + 1)
    }


def dish_claims(pairs: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
    """One dish_name claim per (scene id, dish name), citing that scene's clip text."""
    return [
        {
            "text": f"Món {dish}",
            "kind": "dish_name",
            "dish_name": dish,
            "evidence": [{"kind": "scene_text", "ref": scene_id}],
            "human_review": False,
        }
        for scene_id, dish in pairs
    ]


def disabled_voiceover() -> dict[str, Any]:
    return {
        "enabled": False,
        "script": None,
        "voice_profile_id": None,
        "start_ms": None,
        "max_duration_ms": 8000,
    }


def build_draft(
    pillar: str,
    scenes: Mapping[str, SceneBounds],
    *,
    scene_ids: Sequence[str] | None = None,
    plan: Sequence[tuple[str, int]] | None = None,
    concept_id: str = "concept-1",
    hook: str | None = None,
    claims: Sequence[dict[str, Any]] = (),
    voiceover: dict[str, Any] | None = None,
    caption: str = "Nếu được chọn một món trong mâm này, bạn chọn món nào?",
    target_duration_ms: int | None = None,
    video_format: str | None = None,
) -> dict[str, Any]:
    if plan is not None:
        steps = list(plan)
    elif video_format is not None:
        steps = list(FORMAT_PLANS[video_format])
    else:
        steps = list(PLANS[pillar])
    ids = list(scene_ids if scene_ids is not None else scenes)[: len(steps)]
    assert len(ids) == len(steps), "not enough scenes for the plan"
    hook_text = hook if hook is not None else HOOKS[pillar]
    video: list[dict[str, Any]] = []
    beats: list[dict[str, Any]] = []
    labels: list[str] = []
    at = 0
    for (label, duration), scene_id in zip(steps, ids, strict=True):
        role = label.split("#", 1)[0]
        bounds = scenes[scene_id]
        video.append(
            {
                "scene_id": scene_id,
                "source_in_ms": bounds.start_ms,
                "source_out_ms": bounds.start_ms + duration,
                "timeline_in_ms": at,
                "crop_mode": "smart_9_16",
                "transition_out": "cut",
            }
        )
        if beats and labels[-1] == label:
            beats[-1]["end_ms"] = at + duration
            beats[-1]["scene_ids"].append(scene_id)
        else:
            labels.append(label)
            beats.append(
                {
                    "role": role,
                    "start_ms": at,
                    "end_ms": at + duration,
                    "description": f"{role} beat",
                    "scene_ids": [scene_id],
                }
            )
        at += duration
    total = at
    return {
        "beats": beats,
        "timeline": {
            "schema_version": "1.0",
            "concept_id": concept_id,
            "title": hook_text,
            "pillar": pillar,
            "target_duration_ms": target_duration_ms if target_duration_ms is not None else total,
            "hook": hook_text,
            "tracks": {
                "video": video,
                "text": [
                    {"text": hook_text, "start_ms": 0, "end_ms": 2000, "style": "hook_primary"},
                    {
                        "text": "Bạn chọn món nào?",
                        "start_ms": total - 2500,
                        "end_ms": total,
                        "style": "cta",
                    },
                ],
                "audio": {
                    "music_asset_id": None,
                    "keep_source_audio": True,
                    "ducking": True,
                    "voiceover": voiceover if voiceover is not None else disabled_voiceover(),
                },
            },
            "caption": caption,
            "hashtags": ["nhahangvian", "comviet", "hanoi"],
            "claims": list(claims),
            "editor_notes": [],
        },
    }


def concept(pillar: str, index: int = 1, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "title": f"Ý tưởng {index}",
        "pillar": pillar,
        "hook": HOOKS[pillar],
        "summary": f"Tóm tắt ý tưởng số {index} cho trụ cột {pillar}.",
        "angle": "Cận cảnh hơi nóng và tay gắp.",
        "scene_queries": ["mâm cơm gia đình", "múc canh"],
        "dish_focus": None,
        "novelty_note": "Khác các video gần đây ở nhịp mở đầu.",
        "human_review": False,
        "human_review_reason": None,  # ConceptDraft.human_review_reason: no doubt, no reason
        "format": None,  # ConceptDraft.format: no video format named
    }
    data.update(overrides)
    return data


def concept_batch(pillar: str, count: int = 3) -> dict[str, Any]:
    return {"concepts": [concept(pillar, i) for i in range(1, count + 1)]}
