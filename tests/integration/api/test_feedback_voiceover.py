"""Báo sai reaches the voice-over: a dish staff reported wrong for a scene is not grounded by
that scene's clip text, so a voice-over naming it is blocked like any unverified dish."""

import uuid
from typing import Any

from tests.fakes.tts import FakeTtsProvider
from tests.helpers.feedback import add_feedback
from tests.helpers.render_seed import Library
from tests.helpers.voiceover_rig import Rig, voice
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder
from tests.integration.api.seeds import Draft, seed_draft

from vian_studio.domain.enums import FeedbackEffect
from vian_studio.models import Scene

DISH = "Cá kho tộ"


def _claims(library: Library) -> list[dict[str, Any]]:
    """A dish claim held for a person (it passes the planner whatever the scene says, so only
    the voice-over's own guard decides whether the clip text names the dish)."""
    return [
        {
            "text": DISH,
            "kind": "dish_name",
            "dish_name": DISH,
            "evidence": [{"kind": "scene_text", "ref": library.scene_ids[0]}],
            "human_review": True,
        }
    ]


def _dish_preview(build_env: ApiEnvBuilder) -> tuple[ApiEnv, Rig, Draft, uuid.UUID]:
    """A draft whose voice-over names DISH and whose first clip's transcript says it."""
    env = build_env(tts_provider="gemini")
    env.login()
    rig = Rig(env, FakeTtsProvider("gemini"), menu=True)
    draft = seed_draft(env, voiceover=voice(f"{DISH} thơm nức."), claims=_claims)
    scene_id = uuid.UUID(draft.library.scene_ids[0])
    assert str(scene_id) in {clip.scene_id for clip in draft.draft.timeline.tracks.video}
    with env.factory() as session:
        scene = session.get(Scene, scene_id)
        assert scene is not None
        scene.transcript = "cá kho tộ nóng hổi"
        session.commit()
    return env, rig, draft, scene_id


def test_a_voiceover_grounded_by_its_clip_text_is_synthesized(build_env: ApiEnvBuilder) -> None:
    env, rig, draft, _ = _dish_preview(build_env)
    made = rig.make_voiceover(draft.timeline_id)
    assert made.error is None
    assert made.asset is not None
    assert rig.provider.calls == 1


def test_a_voiceover_naming_a_dish_reported_wrong_for_its_scene_is_blocked(
    build_env: ApiEnvBuilder,
) -> None:
    env, rig, draft, scene_id = _dish_preview(build_env)
    add_feedback(env.factory, [(scene_id, DISH, None, FeedbackEffect.RELABEL)])
    made = rig.make_voiceover(draft.timeline_id)
    assert made.asset is None
    assert "dish" in (made.error or "").lower()
    assert rig.provider.calls == 0
