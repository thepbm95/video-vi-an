import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from vian_studio.sources.schemas import DiscoveredVideo
from vian_studio.sources.yt_dlp_client import YtDlpClient, YtDlpError

FIXTURE = Path(__file__).parents[2] / "fixtures" / "tiktok" / "channel.json"


class FakeRunner:
    def __init__(
        self,
        *,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
        raises: Exception | None = None,
        on_call: Any = None,
    ) -> None:
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode
        self.raises, self.on_call = raises, on_call
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(args), kwargs))
        if self.on_call is not None:
            self.on_call(list(args))
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(list(args), self.returncode, self.stdout, self.stderr)


def _client(runner: FakeRunner, **kwargs: Any) -> YtDlpClient:
    return YtDlpClient(command=("yt-dlp-fake",), runner=runner, timeout=7.0, **kwargs)


def _video(video_id: str = "7300000000000000001") -> DiscoveredVideo:
    return DiscoveredVideo(
        platform_video_id=video_id,
        url=f"https://www.tiktok.com/@vianrestaurant/video/{video_id}",
        caption="c",
    )


def test_discover_parses_fixture_with_argument_list_and_timeout() -> None:
    runner = FakeRunner(stdout=FIXTURE.read_text(encoding="utf-8"))
    videos = _client(runner).discover("https://www.tiktok.com/@vianrestaurant")

    args, kwargs = runner.calls[0]
    assert args[0] == "yt-dlp-fake"
    assert "--dump-single-json" in args and "--flat-playlist" in args
    assert args[-2:] == ["--", "https://www.tiktok.com/@vianrestaurant"]
    assert kwargs["timeout"] == 7.0
    assert not kwargs.get("shell", False)

    first = videos[0]
    assert first.platform_video_id == "7300000000000000001"
    assert first.duration_ms == 23400
    assert first.caption == "Bun bo Hue nong hoi #vian"
    assert first.published_at is not None and first.published_at.tzinfo is not None
    assert first.extracted_meta["uploader"] == "vianrestaurant"
    assert len(videos) == 6  # raw entries; the importer decides what is usable
    assert any(v.platform_video_id is None for v in videos)


def test_discover_rejects_non_http_url() -> None:
    runner = FakeRunner(stdout="{}")
    with pytest.raises(YtDlpError) as exc:
        _client(runner).discover("--exec=calc")
    assert not exc.value.retryable
    assert runner.calls == []


def test_discover_failure_is_retryable_and_sanitized() -> None:
    runner = FakeRunner(
        returncode=1,
        stderr="ERROR: HTTP Error 429 cookie: sessionid=abcd1234 token=sekret123 Bearer abc.def",
    )
    with pytest.raises(YtDlpError) as exc:
        _client(runner).discover("https://www.tiktok.com/@x")
    message = str(exc.value)
    assert exc.value.retryable
    assert "429" in message
    for leaked in ("abcd1234", "sekret123", "abc.def"):
        assert leaked not in message


def test_discover_timeout_and_changed_output_are_retryable() -> None:
    timeout = FakeRunner(raises=subprocess.TimeoutExpired(cmd="x", timeout=7))
    with pytest.raises(YtDlpError) as exc:
        _client(timeout).discover("https://www.tiktok.com/@x")
    assert exc.value.retryable

    for bad in ("not json", json.dumps({"entries": "nope"}), json.dumps([1, 2])):
        with pytest.raises(YtDlpError) as exc2:
            _client(FakeRunner(stdout=bad)).discover("https://www.tiktok.com/@x")
        assert exc2.value.retryable


def test_missing_executable_is_not_retryable() -> None:
    with pytest.raises(YtDlpError) as exc:
        _client(FakeRunner(raises=FileNotFoundError("nope"))).discover("https://www.tiktok.com/@x")
    assert not exc.value.retryable


def test_download_atomically_places_file_and_removes_temp(tmp_path: Path) -> None:
    dest = tmp_path / "raw" / "tiktok" / "7300000000000000001"

    def write_output(args: list[str]) -> None:
        template = Path(args[args.index("-o") + 1])
        out = template.parent / "source.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"video-bytes")

    runner = FakeRunner(on_call=write_output)
    archive = tmp_path / "archive.txt"
    result = _client(runner, archive_file=archive).download(_video(), dest)

    assert result.path == dest / "source.mp4"
    assert result.path.read_bytes() == b"video-bytes"
    assert [p.name for p in dest.iterdir()] == ["source.mp4"]  # temp dir is gone
    args = runner.calls[0][0]
    # yt-dlp must not write the archive itself; the client records it via mark_archived().
    assert "--download-archive" not in args
    assert not archive.exists()
    assert args[-2] == "--"


def test_download_failure_cleans_partial_files(tmp_path: Path) -> None:
    dest = tmp_path / "raw" / "tiktok" / "7300000000000000001"

    def write_partial(args: list[str]) -> None:
        template = Path(args[args.index("-o") + 1])
        template.parent.mkdir(parents=True, exist_ok=True)
        (template.parent / "source.mp4.part").write_bytes(b"half")

    runner = FakeRunner(on_call=write_partial, returncode=1, stderr="ERROR: unable to download")
    with pytest.raises(YtDlpError) as exc:
        _client(runner).download(_video(), dest)
    assert exc.value.retryable
    assert not dest.exists() or list(dest.iterdir()) == []


def test_download_never_overwrites_completed_source(tmp_path: Path) -> None:
    dest = tmp_path / "7300000000000000001"
    dest.mkdir(parents=True)
    (dest / "source.mp4").write_bytes(b"original")
    runner = FakeRunner()
    with pytest.raises(YtDlpError):
        _client(runner).download(_video(), dest)
    assert runner.calls == []
    assert (dest / "source.mp4").read_bytes() == b"original"


def test_download_without_output_file_fails(tmp_path: Path) -> None:
    with pytest.raises(YtDlpError, match="no output") as exc:
        _client(FakeRunner()).download(_video(), tmp_path / "d")
    assert exc.value.retryable


def test_download_wraps_replace_failure_as_retryable_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "d"

    def write_output(args: list[str]) -> None:
        template = Path(args[args.index("-o") + 1])
        template.parent.mkdir(parents=True, exist_ok=True)
        (template.parent / "source.mp4").write_bytes(b"video")

    def locked(*_: Any) -> None:
        raise PermissionError("file locked by antivirus")

    monkeypatch.setattr("vian_studio.sources.yt_dlp_client.os.replace", locked)
    with pytest.raises(YtDlpError) as exc:
        _client(FakeRunner(on_call=write_output)).download(_video(), dest)
    assert exc.value.retryable
    assert not dest.exists() or list(dest.iterdir()) == []


def test_archive_is_owned_by_client_and_mark_is_idempotent(tmp_path: Path) -> None:
    archive = tmp_path / "state" / "archive.txt"
    client = _client(FakeRunner(), archive_file=archive)
    assert not client.is_archived("7300000000000000001")

    client.mark_archived("7300000000000000001")
    client.mark_archived("7300000000000000001")
    client.mark_archived("7300000000000000002")

    assert archive.read_text(encoding="utf-8").splitlines() == [
        "tiktok 7300000000000000001",
        "tiktok 7300000000000000002",
    ]
    assert client.is_archived("7300000000000000001")
    assert not client.is_archived("73000000000000000")  # no prefix matches


def test_mark_archived_without_archive_file_is_noop() -> None:
    _client(FakeRunner()).mark_archived("1")


def test_stderr_is_redacted_before_truncation() -> None:
    # The secret straddles the 1500-char tail boundary; truncating first would leak its tail.
    stderr = "ERROR: boom\n" + "sessionid=" + "S" * 3000
    runner = FakeRunner(returncode=1, stderr=stderr)
    with pytest.raises(YtDlpError) as exc:
        _client(runner).discover("https://www.tiktok.com/@x")
    assert "SSSS" not in str(exc.value)


def test_non_object_entries_are_reported_as_empty_videos() -> None:
    payload = json.dumps({"entries": [1, "x", {"id": "5", "url": "https://t/5"}]})
    videos = _client(FakeRunner(stdout=payload)).discover("https://www.tiktok.com/@x")
    assert len(videos) == 3
    assert videos[0].platform_video_id is None and videos[2].platform_video_id == "5"
