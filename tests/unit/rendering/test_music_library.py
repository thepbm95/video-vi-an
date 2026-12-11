import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.domain.enums import MusicAssetStatus
from vian_studio.domain.errors import InvalidMediaError, MusicRightsError, NotFoundError
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.models import MusicAsset
from vian_studio.rendering.music import MusicLibrary


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def library(settings: Settings) -> MusicLibrary:
    ffmpeg_binary()
    return MusicLibrary(settings, make_factory(settings), resolve_tools(settings))


def make_track(path: Path, *, seconds: float = 2.0, frequency: int = 330) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"sine=frequency={frequency}:duration={seconds}",
            "-c:a", "libmp3lame", str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )  # fmt: skip
    return path


def test_import_hashes_probes_and_activates_with_rights_and_reviewer(
    library: MusicLibrary, settings: Settings, tmp_path: Path
) -> None:
    track = make_track(tmp_path / "in" / "calm.mp3", seconds=2.0)
    reviewer = uuid.uuid4()
    asset = library.import_asset(track, "CC0 từ thư viện nội bộ, hóa đơn #12", reviewer)

    assert asset.status is MusicAssetStatus.ACTIVE
    assert asset.approved_by == str(reviewer)  # text column: the UUID as a string
    assert asset.rights_note == "CC0 từ thư viện nội bộ, hóa đơn #12"
    assert asset.approved_at is not None
    assert 1_800 <= asset.duration_ms <= 2_300
    assert len(asset.hash) == 64
    stored = settings.data_root / asset.file_path
    assert stored.is_file() and stored.is_relative_to(settings.data_root.resolve())
    assert asset.file_path.startswith("music/")
    assert track.is_file()  # the input is only copied


def test_import_is_idempotent_on_the_file_hash(library: MusicLibrary, tmp_path: Path) -> None:
    track = make_track(tmp_path / "a.mp3")
    copy = tmp_path / "b.mp3"
    shutil.copyfile(track, copy)
    first = library.import_asset(track, "licence A", uuid.uuid4())
    second = library.import_asset(copy, "licence A", uuid.uuid4())
    assert first.id == second.id


@pytest.mark.parametrize("note", ["", "   ", "\n\t"])
def test_a_blank_rights_note_never_makes_an_asset(
    library: MusicLibrary, settings: Settings, tmp_path: Path, note: str
) -> None:
    track = make_track(tmp_path / "a.mp3")
    with pytest.raises(MusicRightsError):
        library.import_asset(track, note, uuid.uuid4())
    with make_factory(settings)() as session:
        assert session.query(MusicAsset).count() == 0
    assert not (settings.data_root / "music").exists()


def test_a_missing_reviewer_is_refused(library: MusicLibrary, tmp_path: Path) -> None:
    track = make_track(tmp_path / "a.mp3")
    with pytest.raises(MusicRightsError):
        library.import_asset(track, "licence", None)  # type: ignore[arg-type]


def test_a_file_without_audio_or_garbage_is_refused(library: MusicLibrary, tmp_path: Path) -> None:
    garbage = tmp_path / "x.mp3"
    garbage.write_bytes(b"not audio at all" * 20)
    with pytest.raises(InvalidMediaError):
        library.import_asset(garbage, "licence", uuid.uuid4())
    with pytest.raises(InvalidMediaError):
        library.import_asset(tmp_path / "missing.mp3", "licence", uuid.uuid4())


def test_only_active_assets_with_rights_can_be_used_by_id(
    library: MusicLibrary, tmp_path: Path
) -> None:
    asset = library.import_asset(make_track(tmp_path / "a.mp3"), "licence", uuid.uuid4())
    assert library.approved(str(asset.id)).id == asset.id
    library.retire(asset.id)
    with pytest.raises(MusicRightsError):
        library.approved(str(asset.id))
    with pytest.raises(NotFoundError):
        library.approved(str(uuid.uuid4()))
    with pytest.raises(NotFoundError):
        library.approved("not-a-uuid")


def test_active_ids_lists_only_licensed_assets(library: MusicLibrary, tmp_path: Path) -> None:
    keep = library.import_asset(make_track(tmp_path / "a.mp3", frequency=300), "n", uuid.uuid4())
    gone = library.import_asset(make_track(tmp_path / "b.mp3", frequency=500), "n", uuid.uuid4())
    library.retire(gone.id)
    assert library.active_ids() == frozenset({str(keep.id)})
