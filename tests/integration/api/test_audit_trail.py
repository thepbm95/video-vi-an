"""Every mutating route writes exactly one audit row, in the same transaction as its effect."""

import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from tests.helpers.feedback import add_feedback
from tests.helpers.planning import concept as concept_payload
from tests.helpers.scenes import add_source
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import flagged_claims, seed_draft, seed_render

import vian_studio.api.audit as audit_module
from vian_studio.domain.enums import (
    BrandSnapshotStatus,
    FeedbackKind,
    JobKind,
    MusicAssetStatus,
    TimelineValidationStatus,
)
from vian_studio.models import (
    AuditEvent,
    BrandSnapshot,
    Concept,
    Job,
    MusicAsset,
    Script,
    SourceVideo,
    VoiceProfile,
)

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 200
MENU = {
    "restaurant": "Vị An",
    "source": "Ảnh menu",
    "currency_unit": "nghìn đồng",
    "vat_included": False,
    "notes": [],
    "needs_owner_review": False,
    "owner_approved_on": "2026-10-29",
    "aliases_to_confirm": [],
    "extras": [],
    "items": [{"category": "Canh", "name": "Canh cua mồng tơi", "price": 99, "page": 3}],
    "sets": [],
}
AUDIO = "audio/mpeg"

Case = Callable[[ApiEnv], tuple[Any, str]]


def _audio(env: ApiEnv, path: str) -> Any:
    return env.client.post(path, content=MP3, headers={**env.headers, "Content-Type": AUDIO})


def _png() -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 30, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


def _post(env: ApiEnv, path: str, body: dict[str, Any] | None = None) -> Any:
    return env.client.post(path, headers=env.headers, json=body if body is not None else {})


def _source_with_file(env: ApiEnv) -> uuid.UUID:
    source_id = add_source(env.settings, env.factory)
    with env.factory() as session:
        row = session.get(SourceVideo, source_id)
        assert row is not None
        row.file_path = f"raw/tiktok/{uuid.uuid4().hex[:8]}/source.mp4"
        session.commit()
    return source_id


def _music(env: ApiEnv, status: MusicAssetStatus) -> uuid.UUID:
    with env.factory() as session:
        asset = MusicAsset(
            title="t",
            file_path=f"music/{uuid.uuid4().hex}/track.mp3",
            hash=uuid.uuid4().hex * 2,
            duration_ms=1000,
            status=status,
            rights_note="ok" if status is MusicAssetStatus.ACTIVE else None,
            approved_by="x" if status is MusicAssetStatus.ACTIVE else None,
        )
        session.add(asset)
        session.commit()
        return asset.id


def _profile(env: ApiEnv, *, sample: bool = False) -> str:
    body = {"provider": "manual", "voice": uuid.uuid4().hex[:6], "display_name": "V"}
    profile_id: str = _post(env, "/api/voices", body).json()["id"]
    if sample:
        with env.factory() as session:
            profile = session.get(VoiceProfile, uuid.UUID(profile_id))
            assert profile is not None
            profile.approved_sample_path = f"tts/samples/{profile_id}/sample.mp3"
            session.commit()
    return profile_id


def _upload_menu(env: ApiEnv, data: dict[str, Any]) -> Any:
    return env.client.post(
        "/api/brand/menu",
        content=json.dumps(data, ensure_ascii=False).encode(),
        headers={**env.headers, "Content-Type": "application/json"},
    )


def _flagged_draft(env: ApiEnv) -> uuid.UUID:
    status = TimelineValidationStatus.HUMAN_REVIEW
    return seed_draft(env, status=status, claims=flagged_claims).timeline_id


def _lesson(env: ApiEnv) -> uuid.UUID:
    return add_feedback(env.factory, [], kind=FeedbackKind.OTHER)  # seeded: no audit row


def _redo_ready(env: ApiEnv) -> uuid.UUID:
    draft = seed_draft(env)
    with env.factory() as session:
        script = session.get(Script, draft.script_id)
        assert script is not None
        concept = session.get(Concept, script.concept_id)
        assert concept is not None
        concept.data = concept_payload("food_craving")
        session.commit()
    return draft.timeline_id


def _voiced() -> dict[str, Any]:
    return {
        "enabled": True,
        "script": "Cơm nóng, canh ngọt.",
        "voice_profile_id": None,
        "start_ms": 1000,
        "max_duration_ms": 6000,
    }


CASES: dict[str, Case] = {
    "source.sync": lambda e: (_post(e, "/api/sources/sync"), "source.sync"),
    "source.import": lambda e: (
        e.client.post(
            "/api/sources/import", content=MP4, headers={**e.headers, "Content-Type": "video/mp4"}
        ),
        "source.import",
    ),
    "source.analyze": lambda e: (
        _post(e, f"/api/sources/{_source_with_file(e)}/analyze"),
        "source.analyze",
    ),
    "concept.generate": lambda e: (_post(e, "/api/concepts/generate"), "concept.generate"),
    "render.enqueue": lambda e: (
        _post(e, f"/api/scripts/{seed_draft(e).script_id}/render"),
        "render.enqueue",
    ),
    "claim.approve": lambda e: (
        _post(
            e,
            f"/api/timelines/{_flagged_draft(e)}/claims/0/approve",
        ),
        "claim.approve",
    ),
    "claim.edit": lambda e: (
        e.client.put(
            f"/api/timelines/{_flagged_draft(e)}/claims/0",
            headers=e.headers,
            json={"text": "Mở cửa lúc 9 giờ"},
        ),
        "claim.edit",
    ),
    "timeline.feature": lambda e: (
        e.client.put(
            f"/api/timelines/{seed_draft(e).timeline_id}/featured",
            headers=e.headers,
            json={"featured": True},
        ),
        "timeline.feature",
    ),
    "concept.review_approve": lambda e: (
        _post(
            e,
            f"/api/timelines/{seed_draft(e, report={'concept_human_review': True}).timeline_id}"
            "/concept-review/approve",
        ),
        "concept.review_approve",
    ),
    "review.approve": lambda e: (
        _post(e, f"/api/reviews/{seed_render(e, seed_draft(e).timeline_id)}/approve"),
        "review.approve",
    ),
    "review.reject": lambda e: (
        _post(
            e, f"/api/reviews/{seed_render(e, seed_draft(e).timeline_id)}/reject", {"notes": "x"}
        ),
        "review.reject",
    ),
    "review.revise": lambda e: (
        _post(
            e, f"/api/reviews/{seed_render(e, seed_draft(e).timeline_id)}/revise", {"notes": "x"}
        ),
        "review.revise",
    ),
    "brand.import_menu": lambda e: (
        e.client.post(
            "/api/brand/menu",
            content=json.dumps(MENU, ensure_ascii=False).encode(),
            headers={**e.headers, "Content-Type": "application/json"},
        ),
        "brand.import_menu",
    ),
    "music.upload": lambda e: (_audio(e, "/api/music/uploads"), "music.upload"),
    "music.import": lambda e: (
        _post(
            e,
            "/api/music",
            {
                "upload_id": _audio(e, "/api/music/uploads").json()["upload_id"],
                "rights_note": "Tự sáng tác, chủ nhà hàng sở hữu",
            },
        ),
        "music.import",
    ),
    "music.approve": lambda e: (
        _post(
            e,
            f"/api/music/{_music(e, MusicAssetStatus.PENDING)}/approve",
            {"rights_note": "Giấy phép số 1"},
        ),
        "music.approve",
    ),
    "music.retire": lambda e: (
        _post(e, f"/api/music/{_music(e, MusicAssetStatus.ACTIVE)}/retire"),
        "music.retire",
    ),
    "voice.register": lambda e: (
        _post(
            e,
            "/api/voices",
            {"provider": "gemini", "voice": "Kore", "display_name": "Kore"},
        ),
        "voice.register",
    ),
    "voice.sample_upload": lambda e: (
        _audio(e, f"/api/voices/{_profile(e)}/sample"),
        "voice.sample_upload",
    ),
    "voice.activate": lambda e: (
        _post(e, f"/api/voices/{_profile(e, sample=True)}/activate"),
        "voice.activate",
    ),
    "voice.deactivate": lambda e: (
        _post(e, f"/api/voices/{_profile(e)}/deactivate"),
        "voice.deactivate",
    ),
    "voiceover.upload": lambda e: (
        _audio(e, f"/api/timelines/{seed_draft(e, voiceover=_voiced()).timeline_id}/voiceover"),
        "voiceover.upload",
    ),
    "feedback.create": lambda e: (
        _post(
            e,
            f"/api/timelines/{seed_draft(e).timeline_id}/feedback",
            {"kind": "other", "reason": "Sai nhịp"},
        ),
        "feedback.create",
    ),
    "feedback.retire": lambda e: (
        _post(e, f"/api/feedback/{_lesson(e)}/retire"),
        "feedback.retire",
    ),
    "timeline.redo": lambda e: (
        _post(
            e,
            f"/api/timelines/{_redo_ready(e)}/feedback",
            {"kind": "other", "reason": "Làm lại", "action": "redo"},
        ),
        "timeline.redo",
    ),
    "timeline.delete": lambda e: (
        _post(
            e,
            f"/api/timelines/{seed_draft(e).timeline_id}/feedback",
            {"kind": "bad_idea", "reason": "Bỏ", "action": "delete"},
        ),
        "timeline.delete",
    ),
    "restaurant.update": lambda e: (
        e.client.put(
            "/api/restaurant-info",
            headers=e.headers,
            json={
                "display_name": "Vị An",
                "branches": [{"name": "Cơ sở 1", "address": "1 Phố Huế, Hà Nội"}],
            },
        ),
        "restaurant.update",
    ),
    "restaurant.map_upload": lambda e: (
        e.client.post(
            "/api/restaurant-info/map",
            content=_png(),
            headers={**e.headers, "Content-Type": "image/png"},
        ),
        "restaurant.map_upload",
    ),
    "settings.update": lambda e: (
        e.client.put(
            "/api/settings",
            headers=e.headers,
            json={"values": {"tiktok_channel_url": "https://www.tiktok.com/@other"}},
        ),
        "settings.update",
    ),
}


def _audits(env: ApiEnv) -> list[str]:
    with env.factory() as session:
        return [row.action for row in session.scalars(select(AuditEvent))]


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_mutating_route_writes_exactly_one_audit_row(env: ApiEnv, name: str) -> None:
    """The case may call helper routes first (they audit themselves); the route under test adds
    exactly one row of its own action and nothing else."""
    response, action = CASES[name](env)
    assert response.status_code in (200, 201, 202), response.text
    actions = _audits(env)
    assert actions.count(action) == 1, actions
    helpers = {"auth.login", "voice.register", "music.upload", "voiceover.upload"}
    assert set(actions) - helpers <= {action}, actions


def test_the_audit_row_names_the_signed_in_reviewer(env: ApiEnv) -> None:
    user_id = env.client.get("/api/session").json()["user_id"]
    _post(env, "/api/concepts/generate")
    with env.factory() as session:
        row = session.scalars(
            select(AuditEvent).where(AuditEvent.action == "concept.generate")
        ).one()
    assert row.actor_id == user_id


# ------------------------------------------------------------------------------ same transaction


def _failing_client(env: ApiEnv) -> TestClient:
    return TestClient(
        env.app,
        base_url="http://localhost",
        client=("127.0.0.1", 1),
        raise_server_exceptions=False,
        cookies=env.client.cookies,
    )


def _fail_audit(monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    real = audit_module.AuditService.record

    def record(self: Any, actor: Any, name: str, *args: Any, **kwargs: Any) -> None:
        if name == action:
            raise RuntimeError("audit store unavailable")
        real(self, actor, name, *args, **kwargs)

    monkeypatch.setattr(audit_module.AuditService, "record", record)


def test_menu_import_and_its_audit_commit_together(
    env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the audit row cannot be written, a replacing menu is not approved: the menu in use
    stays the active one."""
    assert _upload_menu(env, MENU).status_code == 200
    with env.factory() as session:
        before = session.scalars(
            select(BrandSnapshot).where(BrandSnapshot.status == BrandSnapshotStatus.APPROVED)
        ).one()
        before_id = before.id
    changed = {**MENU, "items": [{**MENU["items"][0], "name": "Cá kho tộ"}]}
    _fail_audit(monkeypatch, "brand.import_menu")
    response = _failing_client(env).post(
        "/api/brand/menu",
        content=json.dumps(changed, ensure_ascii=False).encode(),
        headers={**env.headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 500
    with env.factory() as session:
        approved = list(
            session.scalars(
                select(BrandSnapshot).where(BrandSnapshot.status == BrandSnapshotStatus.APPROVED)
            )
        )
        assert [row.id for row in approved] == [before_id]


@pytest.mark.parametrize(
    ("action", "call"),
    [
        (
            "voice.register",
            lambda c, h: c.post(
                "/api/voices",
                headers=h,
                json={"provider": "manual", "voice": "kore", "display_name": "Kore"},
            ),
        ),
        (
            "concept.generate",
            lambda c, h: c.post("/api/concepts/generate", headers=h, json={}),
        ),
        ("source.sync", lambda c, h: c.post("/api/sources/sync", headers=h)),
    ],
)
def test_no_audit_means_no_effect(
    env: ApiEnv,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    call: Callable[[TestClient, dict[str, str]], Any],
) -> None:
    _fail_audit(monkeypatch, action)
    assert call(_failing_client(env), env.headers).status_code == 500
    with env.factory() as session:
        assert not list(session.scalars(select(VoiceProfile)))
        assert session.scalar(select(func.count()).select_from(Job)) == 0


def test_music_import_is_queued_and_audited_together(
    env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload_id = _audio(env, "/api/music/uploads").json()["upload_id"]
    _fail_audit(monkeypatch, "music.import")
    response = _failing_client(env).post(
        "/api/music",
        headers=env.headers,
        json={"upload_id": upload_id, "rights_note": "Tự sáng tác, chủ nhà hàng sở hữu"},
    )
    assert response.status_code == 500
    with env.factory() as session:
        assert not list(session.scalars(select(Job).where(Job.kind == JobKind.MUSIC_IMPORT)))
