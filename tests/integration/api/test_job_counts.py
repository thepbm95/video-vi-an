"""GET /api/jobs/counts: per-kind status counts from one grouped query."""

from sqlalchemy import event
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder

from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.models import Job


def _seed(env: ApiEnv, rows: list[tuple[JobKind, JobStatus, int]]) -> None:
    with env.factory() as session:
        n = 0
        for kind, status, count in rows:
            for _ in range(count):
                n += 1
                session.add(Job(kind=kind, status=status, dedupe_key=f"c-{n}", payload={}))
        session.commit()


def _zero() -> dict[str, int]:
    return {"queued": 0, "running": 0, "succeeded": 0, "failed": 0}


def test_counts_for_requested_kinds_match_seeded_rows(env: ApiEnv) -> None:
    _seed(
        env,
        [
            (JobKind.SOURCE_IMPORT, JobStatus.SUCCEEDED, 3),
            (JobKind.SOURCE_IMPORT, JobStatus.FAILED, 1),
            (JobKind.SOURCE_ANALYZE, JobStatus.RUNNING, 2),
            (JobKind.SOURCE_ANALYZE, JobStatus.QUEUED, 4),
            (JobKind.EXPORT, JobStatus.QUEUED, 5),
        ],
    )
    res = env.client.get(
        "/api/jobs/counts",
        params=[("kind", "source_import"), ("kind", "source_analyze"), ("kind", "source_index")],
    )
    assert res.status_code == 200, res.text
    assert res.json() == {
        "source_import": {**_zero(), "succeeded": 3, "failed": 1},
        "source_analyze": {**_zero(), "running": 2, "queued": 4},
        "source_index": _zero(),
    }


def test_counts_without_kind_lists_every_kind(env: ApiEnv) -> None:
    _seed(env, [(JobKind.EXPORT, JobStatus.QUEUED, 2)])
    body = env.client.get("/api/jobs/counts").json()
    assert set(body) == {kind.value for kind in JobKind}
    assert body["export"] == {**_zero(), "queued": 2}
    assert body["source_import"] == _zero()


def test_counts_is_not_answered_by_the_job_id_route(env: ApiEnv) -> None:
    res = env.client.get("/api/jobs/counts")
    assert res.status_code == 200, res.text  # the {job_id} route would give 422 (not a UUID)


def test_counts_unknown_kind_is_rejected(env: ApiEnv) -> None:
    assert env.client.get("/api/jobs/counts", params={"kind": "nope"}).status_code == 422


def test_counts_uses_one_select(env: ApiEnv) -> None:
    _seed(env, [(JobKind.EXPORT, JobStatus.QUEUED, 1)])
    statements: list[str] = []

    def record(_conn: object, _cur: object, statement: str, *_rest: object) -> None:
        statements.append(statement)

    engine = env.factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", record)
    try:
        res = env.client.get("/api/jobs/counts", params={"kind": "export"})
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert res.status_code == 200
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1 and "GROUP BY" in selects[0].upper(), statements


def test_counts_requires_login(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    response = api.client.get("/api/jobs/counts")
    assert response.status_code == 401
