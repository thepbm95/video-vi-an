"""The API serves the built (static-export) web UI at `/` without touching `/api`."""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.config import Settings, resolve_web_root
from vian_studio.main import create_app

OUTSIDE = "SECRET-OUTSIDE-THE-WEB-ROOT"

PAGES = {
    "index.html": "<html>HOME</html>",
    "404.html": "<html>NOT-FOUND-PAGE</html>",
    "ideas/index.html": "<html>IDEAS</html>",
    "jobs/index.html": "<html>JOBS</html>",
    "jobs/preview/index.html": "<html>JOB-PLACEHOLDER</html>",
    # Left over from a build made before the /reviews pages were removed: not handed out for
    # ids any more, because `reviews` is no longer a dynamic section.
    "reviews/preview/index.html": "<html>REVIEW-PLACEHOLDER</html>",
    "settings/index.html": "<html>SETTINGS</html>",
    "sources/index.html": "<html>SOURCES</html>",
    "sources/preview/index.html": "<html>SOURCE-PLACEHOLDER</html>",
    "sources/search/index.html": "<html>SEARCH</html>",
    "jobs/preview/index.txt": "RSC-PAYLOAD",
    "_next/static/chunks/app-1a2b3c.js": "console.log('app');",
    "_next/static/css/site.css": "body{margin:0}",
    "_next/static/chunks/app/jobs/[id]/page-9f.js": "page();",
    "favicon.ico": "ICO",
    ".env": "VIAN_SESSION_SECRET=dotfile-secret",
    ".git/config": "dotfile-secret",
    "_next/static/chunks/app-1a2b3c.js.map": "DOTMAP-SECRET",
    "notes": "no extension, not a build file",
}


@pytest.fixture
def web_root(tmp_path: Path) -> Path:
    root = tmp_path / "site" / "out"
    for relative, content in PAGES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (tmp_path / "site" / "outside.txt").write_text(OUTSIDE, encoding="utf-8")
    return root


def local_client(tmp_path: Path, web_root: Path, **overrides: object) -> TestClient:
    settings = make_settings(tmp_path, web_root=web_root, **overrides)
    app = create_app(settings, session_factory=make_factory(settings))
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234))


@pytest.fixture
def client(tmp_path: Path, web_root: Path) -> TestClient:
    return local_client(tmp_path, web_root)


def test_root_serves_the_home_page_with_security_headers(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.text == PAGES["index.html"]
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    policy = response.headers["content-security-policy"]
    assert "default-src 'none'" not in policy
    assert "script-src 'self'" in policy
    assert "connect-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "object-src 'none'" in policy


def test_trailing_slash_pages_are_served_and_bare_paths_redirect(client: TestClient) -> None:
    assert client.get("/ideas/").text == PAGES["ideas/index.html"]
    assert client.get("/settings/").text == PAGES["settings/index.html"]
    assert client.get("/ideas/index.html").text == PAGES["ideas/index.html"]
    moved = client.get("/ideas?x=1", follow_redirects=False)
    assert moved.status_code == 308
    assert moved.headers["location"] == "/ideas/?x=1"


def test_next_static_assets_are_immutable_and_typed(client: TestClient) -> None:
    script = client.get("/_next/static/chunks/app-1a2b3c.js")
    assert script.status_code == 200
    assert script.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert script.headers["content-type"].startswith("text/javascript")
    style = client.get("/_next/static/css/site.css")
    assert style.headers["content-type"].startswith("text/css")
    assert client.get("/favicon.ico").status_code == 200
    bracketed = client.get("/_next/static/chunks/app/jobs/%5Bid%5D/page-9f.js")
    assert bracketed.status_code == 200
    assert bracketed.text == "page();"


def test_font_files_are_served_with_their_font_types(client: TestClient, web_root: Path) -> None:
    # The studio ships its own text fonts (phase B): .ttf must not fall back to octet-stream.
    for name, media_type in (
        ("_next/static/media/house-bold.ttf", "font/ttf"),
        ("_next/static/media/house.woff2", "font/woff2"),
    ):
        path = web_root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x00\x01\x00\x00FONT")
        response = client.get("/" + name)
        assert response.status_code == 200
        assert response.headers["content-type"] == media_type
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_head_has_headers_and_no_body(client: TestClient) -> None:
    response = client.head("/ideas/")
    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize(
    ("path", "page"),
    [
        ("/jobs/3f2b9c1e-aaaa-4bbb-8ccc-0123456789ab/", "jobs/preview/index.html"),
        ("/sources/3f2b9c1e-aaaa-4bbb-8ccc-0123456789ab/", "sources/preview/index.html"),
        ("/jobs/preview/", "jobs/preview/index.html"),
        ("/jobs/abc_123-X/", "jobs/preview/index.html"),
    ],
)
def test_dynamic_ids_get_the_placeholder_page(client: TestClient, path: str, page: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert response.text == PAGES[page]
    assert response.headers["cache-control"] == "no-cache"


def test_real_pages_win_over_the_dynamic_fallback(client: TestClient) -> None:
    assert client.get("/sources/search/").text == PAGES["sources/search/index.html"]
    assert client.get("/jobs/").text == PAGES["jobs/index.html"]


def test_dynamic_id_without_trailing_slash_redirects(client: TestClient) -> None:
    moved = client.get("/jobs/abc-1", follow_redirects=False)
    assert moved.status_code == 308
    assert moved.headers["location"] == "/jobs/abc-1/"


@pytest.mark.parametrize(
    "path",
    [
        "/jobs/a/b/",  # more than one segment
        "/jobs/bad%20id/",  # not an id
        "/jobs/%3Cscript%3E/",
        "/reviews/abc/",  # no longer a dynamic section (its pages were removed)
        "/reviews/3f2b9c1e-aaaa-4bbb-8ccc-0123456789ab/",
        "/settings/abc/",  # not a dynamic section
        "/ideas/abc/",
        "/nope/",
        "/nope.js",
        "/_next/static/missing.js",
        "/jobs/abc/index.txt",  # RSC payloads only exist for the placeholder
    ],
)
def test_unknown_paths_get_the_404_page(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404
    assert response.text == PAGES["404.html"]
    assert response.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize(
    "path",
    [
        "/.env",
        "/.git/config",
        "/_next/static/chunks/app-1a2b3c.js.map",
        "/notes",
        "/index.html.",  # Windows strips the trailing dot
        "/ideas./",
        "/ideas/index.html.",
        "/INDEX.HTML",
        "/Index.html",
        "/IDEAS/",
        "/Ideas/index.html",
        "/_NEXT/static/chunks/app-1a2b3c.js",
        "/_next/static/chunks/APP-1A2B3C.JS",
        "/FAVICON.ICO",
        "/JOBS/preview/",
    ],
)
def test_only_the_canonical_spelling_of_build_files_is_served(
    client: TestClient, path: str
) -> None:
    response = client.get(path)
    assert response.status_code == 404
    for secret in ("dotfile-secret", "DOTMAP-SECRET", "no extension"):
        assert secret not in response.text
    assert response.text == PAGES["404.html"]


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
@pytest.mark.parametrize("path", ["/", "/ideas/", "/jobs/abc/", "/_next/static/css/site.css"])
def test_unsafe_methods_on_page_paths_get_405(client: TestClient, method: str, path: str) -> None:
    response = getattr(client, method)(path)
    assert response.status_code == 405
    assert response.headers["allow"] == "GET, HEAD"
    assert response.headers["content-type"].startswith("application/json")
    assert "HOME" not in response.text


def test_unsafe_methods_on_unknown_or_api_paths_are_unchanged(client: TestClient) -> None:
    assert client.post("/nope/").status_code == 404
    assert client.post("/api/does-not-exist").status_code == 401
    client.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    assert client.post("/api/does-not-exist").status_code in {403, 404}


def test_unknown_api_paths_stay_json_never_html(client: TestClient) -> None:
    anonymous = client.get("/api/does-not-exist")
    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "not_authenticated"
    client.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["error"]["code"] == "not_found"
    assert client.get("/api").status_code in {401, 404}
    assert "NOT-FOUND-PAGE" not in client.get("/api/").text
    assert client.get("/api/health").json() == {"status": "ok"}
    # an unsafe method on an unknown path is not answered with a page either
    unknown_post = client.post("/ideas/", headers={"x-csrf-token": "x"})
    assert unknown_post.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize(
    "path",
    [
        "/%2e%2e/outside.txt",
        "/%2E%2E/outside.txt",
        "/..%2foutside.txt",
        "/%5c..%5coutside.txt",
        "/..%5coutside.txt",
        "/ideas/%2e%2e/%2e%2e/outside.txt",
        "/_next/static/../../../outside.txt",
        "/_next/%2e%2e/%2e%2e/%2e%2e/outside.txt",
        "/%2f%2foutside.txt",
        "/C:/Windows/win.ini",
        "/%43%3a/Windows/win.ini",
        "/index.html::$DATA",
        "/%00",
        "/ideas/%00/",
        "/./outside.txt",
        "/%2e/%2e%2e/outside.txt",
    ],
)
def test_path_traversal_is_never_served(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert OUTSIDE not in response.text
    assert response.status_code in {404, 400}
    assert "win.ini" not in response.text


@pytest.mark.parametrize(
    "path",
    [
        "//outside.txt",
        "/..",
        "/../",
        "/../outside.txt",
        "/ideas/../../outside.txt",
        "/..\\outside.txt",
        "\\outside.txt",
        "/ideas\\..\\..\\outside.txt",
        "outside.txt",
        "/ideas//",
        "/%s" % ("a" * 300),
    ],
)
def test_raw_asgi_paths_that_clients_would_normalize_are_never_served(
    tmp_path: Path, web_root: Path, path: str
) -> None:
    settings = make_settings(tmp_path, web_root=web_root)
    app = create_app(settings, session_factory=make_factory(settings))
    sent: list[dict[str, object]] = []

    messages = iter([{"type": "http.request", "body": b"", "more_body": False}])

    async def receive() -> dict[str, object]:
        return next(messages, {"type": "http.disconnect"})

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"host", b"localhost")],
        "client": ("127.0.0.1", 1234),
        "server": ("localhost", 80),
    }
    asyncio.run(app(scope, receive, send))  # type: ignore[arg-type]
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(bytes(m["body"]) for m in sent if m["type"] == "http.response.body")  # type: ignore[call-overload]
    assert start["status"] in {400, 404}
    assert OUTSIDE.encode() not in body


def test_link_or_junction_pointing_outside_the_web_root_is_not_served(
    tmp_path: Path, web_root: Path
) -> None:
    outside_dir = tmp_path / "site" / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "index.html").write_text(OUTSIDE, encoding="utf-8")
    link = web_root / "leak"
    try:
        link.symlink_to(outside_dir, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        done = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside_dir)], capture_output=True
        )
        if done.returncode != 0:
            pytest.skip("cannot create a symlink or junction here")
    client = local_client(tmp_path, web_root)
    for path in ("/leak/", "/leak/index.html"):
        response = client.get(path)
        assert response.status_code == 404
        assert OUTSIDE not in response.text


def test_without_a_web_build_the_api_is_unchanged(tmp_path: Path) -> None:
    client = local_client(tmp_path, tmp_path / "missing" / "out")
    for path in ("/", "/ideas/"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["error"]["code"] == "not_found"
    assert client.get("/api/health").status_code == 200


def test_shared_test_settings_never_pick_up_a_local_web_build(tmp_path: Path) -> None:
    """A developer's `pnpm build` (git-ignored apps/web/out) must not change unrelated API tests."""
    web_root = resolve_web_root(make_settings(tmp_path))
    assert web_root.is_relative_to(tmp_path.resolve())
    assert not web_root.exists()
    explicit = tmp_path / "chosen"
    assert resolve_web_root(make_settings(tmp_path, web_root=explicit)) == explicit.resolve()


def test_default_web_root_is_the_repository_build_folder() -> None:
    default = resolve_web_root(Settings(_env_file=None, web_root=None))
    assert default.parts[-3:] == ("apps", "web", "out")


def test_a_directory_without_index_html_is_not_a_web_build(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    response = local_client(tmp_path, empty).get("/")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_local_mode_static_files_need_no_session_but_api_does(client: TestClient) -> None:
    assert client.get("/").status_code == 200
    assert client.get("/_next/static/chunks/app-1a2b3c.js").status_code == 200
    assert client.get("/api/jobs").status_code == 401
    assert client.get("/api/session").json()["authenticated"] is False


def test_local_mode_refuses_non_loopback_peers_even_for_static_files(
    tmp_path: Path, web_root: Path
) -> None:
    settings = make_settings(tmp_path, web_root=web_root)
    app = create_app(settings, session_factory=make_factory(settings))
    remote = TestClient(app, base_url="http://localhost", client=("192.168.1.50", 1234))
    assert remote.get("/").status_code == 403
    assert remote.get("/_next/static/chunks/app-1a2b3c.js").status_code == 403


def test_the_login_page_and_assets_are_served_without_a_session(
    tmp_path: Path, web_root: Path
) -> None:
    settings = make_settings(tmp_path, web_root=web_root)
    app = create_app(settings, session_factory=make_factory(settings))
    remote = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1234))
    home = remote.get("/")
    assert home.status_code == 200
    assert home.text == PAGES["index.html"]
    assert home.headers["x-frame-options"] == "DENY"
    assert "script-src 'self'" in home.headers["content-security-policy"]
    assert remote.get("/jobs/abc/").status_code == 200
    assert remote.get("/_next/static/css/site.css").status_code == 200
    assert remote.get("/api/jobs").status_code == 401
    assert remote.get("/api/does-not-exist").status_code == 401
    assert remote.get("/api/session").json()["authenticated"] is False
    ok = remote.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    assert ok.status_code == 200
    assert remote.get("/api/does-not-exist").json()["error"]["code"] == "not_found"
