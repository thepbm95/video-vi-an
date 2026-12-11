"""The web reads why the AI doubts an idea from the timeline's validation report."""

from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import seed_draft


def test_the_reason_reaches_the_web_in_the_validation_report(env: ApiEnv) -> None:
    reason = "Món này chưa có trong menu đã duyệt."
    draft = seed_draft(env, report={"concept_human_review": True, "concept_review_reason": reason})
    detail = env.client.get(f"/api/timelines/{draft.timeline_id}").json()
    assert detail["validation_report"]["concept_review_reason"] == reason
    assert detail["validation_report"]["concept_human_review"] is True


def test_an_older_draft_without_a_reason_still_reads_fine(env: ApiEnv) -> None:
    draft = seed_draft(env, report={"concept_human_review": True})
    report = env.client.get(f"/api/timelines/{draft.timeline_id}").json()["validation_report"]
    assert report["concept_human_review"] is True
    assert "concept_review_reason" not in report
