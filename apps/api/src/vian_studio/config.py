import logging
from datetime import UTC, timedelta, timezone, tzinfo
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from vian_studio.domain.errors import UnsafePathError

logger = logging.getLogger(__name__)


def find_repo_root(candidate: Path, *, cwd: Path) -> Path:
    """`candidate` when it is a source checkout (has `pyproject.toml`); otherwise this is a
    non-editable install (a wheel in site-packages) and the working directory is used instead,
    with a warning: set VIAN_DATA_ROOT / VIAN_DATABASE_URL explicitly there."""
    if (candidate / "pyproject.toml").is_file():
        return candidate
    logger.warning(
        "vian_studio is not running from a source checkout; defaults are relative to %s. "
        "Set VIAN_DATA_ROOT and VIAN_DATABASE_URL explicitly.",
        cwd,
    )
    return cwd


# The repository root (config.py is apps/api/src/vian_studio/config.py). Defaults and relative
# paths are anchored here, never to the current directory, so the CLIs and the worker find the
# same data from anywhere.
_HERE_PARENTS = Path(__file__).resolve().parents
REPO_ROOT = find_repo_root(
    _HERE_PARENTS[4] if len(_HERE_PARENTS) > 4 else Path.cwd().resolve(), cwd=Path.cwd().resolve()
)
_SQLITE_PREFIX = "sqlite:///"

# Zones without daylight saving that Windows (no IANA database installed) must still resolve.
_FIXED_ZONES: dict[str, tzinfo] = {
    "Asia/Ho_Chi_Minh": timezone(timedelta(hours=7), "ICT"),
    "Asia/Saigon": timezone(timedelta(hours=7), "ICT"),
    "Asia/Bangkok": timezone(timedelta(hours=7), "ICT"),
    "UTC": UTC,
}


def resolve_timezone(name: str) -> tzinfo:
    """The IANA zone `name`; a few fixed-offset zones also work without the tz database."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        fixed = _FIXED_ZONES.get(name)
        if fixed is None:
            raise ValueError(f"unknown time zone {name!r}") from None
        return fixed


class Settings(BaseSettings):
    """Application settings, loaded from VIAN_* environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_prefix="VIAN_",
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_root: Path = REPO_ROOT / "data"
    database_url: str = f"{_SQLITE_PREFIX}{(REPO_ROOT / 'data' / 'vian.db').as_posix()}"
    host: str = "127.0.0.1"
    port: int = 8000
    session_ttl_s: int = 12 * 3600
    # Session cookie `Secure` flag: "auto" = only on https requests (a Secure cookie is dropped by
    # browsers over plain http), "always" to force it, "never" to disable.
    cookie_secure: Literal["auto", "always", "never"] = "auto"
    # Browser origins that may call the API with credentials from another origin. No wildcard.
    cors_allowed_origins: list[str] = []
    # Host header allow-list (DNS-rebinding guard): any other Host header is refused.
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "[::1]"]
    # Official channel the API may queue (never taken from a request).
    tiktok_channel_url: str = "https://www.tiktok.com/@nhahangvian"
    # Upload limits (bytes; voice recordings use `tts_max_upload_bytes`). Uploads are stored
    # under the data root with generated names, never the client's file name.
    upload_max_video_bytes: int = 2 * 1024 * 1024 * 1024
    upload_max_music_bytes: int = 50 * 1024 * 1024
    # Voice-over (vian_studio.speech): "manual" = a recording the owner made in Gemini/AI Studio
    # and uploads per draft (default, no key needed); "gemini" = optional AI Studio adapter;
    # "none" = voice-over off.
    tts_provider: Literal["none", "manual", "gemini"] = "manual"
    # Optional, free Google AI Studio key. Only read from the environment/.env, never stored.
    gemini_api_key: SecretStr = SecretStr("")
    gemini_tts_model: str = "gemini-2.5-flash-preview-tts"
    gemini_timeout_s: float = 60.0
    # Uploaded voice-over recordings larger than this are refused without being read.
    tts_max_upload_bytes: int = 25 * 1024 * 1024
    # Pronunciation QC (speech/qc.py): below either threshold a person must listen.
    tts_qc_min_confidence: float = 0.6
    tts_qc_min_coverage: float = 0.8
    # Rendering (vian_studio.rendering) and automated QC (vian_studio.qc). 1080x1920 review file,
    # 540x960 preview. A font with Vietnamese diacritics is required for on-screen text; None ->
    # first of the usual system fonts (Arial/Segoe UI on Windows, DejaVu on Linux).
    render_fps: int = 30
    render_font_path: Path | None = None
    render_preset: str = "medium"
    # Finish grade (rendering/filtergraph.py `finish_grade`): sharper, glossier, warmer dish in
    # every cell of every clip. Off by default: the filter graph is then exactly what it was.
    render_finish_grade: bool = False
    render_timeout_s: float = 900.0
    render_dissolve_ms: int = 300
    # Owner audio policy (rendering/audio_policy.py): "mute" drops the source clips' audio entirely;
    # render_music_asset_id is the approved music bed used when a plan names none;
    # render_allow_silent explicitly permits an export without any sound.
    render_source_audio: Literal["keep", "mute"] = "keep"
    render_music_asset_id: str | None = None
    render_allow_silent: bool = False
    # Technical QC thresholds (qc/technical.py).
    qc_min_duration_ms: int = 13_500
    qc_max_duration_ms: int = 61_500
    qc_black_min_ms: int = 500
    qc_silence_min_ms: int = 2_000
    # Media tools: None -> looked up on PATH via `shutil.which`.
    ffmpeg_path: Path | None = None
    ffprobe_path: Path | None = None
    # PySceneDetect: AdaptiveDetector first, ContentDetector as fallback (media/scene_detector.py).
    scene_adaptive_threshold: float = 3.0
    scene_content_threshold: float = 27.0
    scene_min_length_ms: int = 500
    # Local intelligence adapters (vian_studio.intelligence). The ML packages live in the
    # optional `ml` extra and are imported only when an adapter is built; "none" disables one.
    transcriber_provider: Literal["none", "faster_whisper"] = "faster_whisper"
    whisper_model: str = "medium"
    whisper_device: Literal["auto", "cpu", "cuda"] = "auto"
    whisper_compute_type: str = "int8"
    whisper_vad_filter: bool = True
    whisper_beam_size: int = 5
    transcript_language: str = "vi"
    ocr_provider: Literal["none", "easyocr"] = "easyocr"
    ocr_languages: list[str] = ["vi", "en"]
    ocr_device: Literal["auto", "cpu", "cuda"] = "auto"
    ocr_min_confidence: float = 0.3
    embedder_provider: Literal["none", "open_clip"] = "open_clip"
    # Multilingual OpenCLIP (XLM-R text tower) so Vietnamese queries match keyframes.
    embedder_model: str = "xlm-roberta-base-ViT-B-32"
    embedder_pretrained: str = "laion5b_s13b_b90k"
    embedder_device: Literal["auto", "cpu", "cuda"] = "auto"
    embedder_batch_size: int = 16
    # Bump on any model/preprocessing change: a new version is a new namespace
    # `indexes/<version>-<model_key>/` (see intelligence/index.py).
    embedder_version: str = "oc-xlmr-b32-laion5b-v1"
    # Worker: how often (idle) to queue `source_index` for sources with unembedded scenes.
    index_sweep_interval_s: float = 300.0
    # Scene search score weights (see intelligence/scene_search.py `combine_score`).
    search_weight_similarity: float = 0.6
    search_weight_lexical: float = 0.25
    search_weight_quality: float = 0.1
    search_weight_recency: float = 0.05
    search_weight_reuse: float = 0.2
    search_recency_half_life_days: float = 180.0
    search_reuse_window_days: float = 30.0
    # Spec §9.3: two APPROVED exports in a row must not share a scene. With one new dish and a
    # small batch of clips that cannot be met; the owner may turn the rule off here (env
    # VIAN_ALLOW_CONSECUTIVE_SCENE_REUSE=true). It governs the planner, the render gate and the
    # approval gate together.
    allow_consecutive_scene_reuse: bool = False
    search_reuse_saturation: int = 3
    # A scripted-but-not-rendered use of a scene counts this much of a rendered one.
    search_weight_planned_use: float = 0.5
    search_planned_scan_limit: int = 50
    # Báo sai (intelligence/corrections.py): a scene reported as a bad cut loses this much score
    # in scene search (once, however many reports) while the lesson is active.
    search_feedback_demote: float = 0.3
    # Evidence resolver: a clip phrase within this many edits of a menu name (folded form, names
    # of 8+ letters) is a "near" match: it can only ever be `provisional`, never `verified`.
    evidence_max_edit_distance: int = 1
    # Claude transport (vian_studio.planning.claude_client). "cli" runs the logged-in Claude
    # Code CLI headless (`claude -p`, subscription auth); an API-key adapter can be added later.
    claude_provider: Literal["cli"] = "cli"
    # None -> `shutil.which("claude")`. An npm `claude.cmd` shim is resolved to its claude.exe.
    claude_cli_path: Path | None = None
    # Inserted before the CLI flags (e.g. a wrapper script); normally empty.
    claude_cli_prefix_args: list[str] = []
    # Empty -> the CLI's default model. Aliases ("sonnet", "opus") or full model names.
    claude_model: str = ""
    # Model for editorial QC; empty -> `claude_model` (Spec §7.3: stronger model only for QC).
    claude_qc_model: str = ""
    claude_timeout_s: float = 300.0
    # A job waiting for Claude (account being switched, usage limit until its reset) is re-queued
    # without using up an attempt; past this many hours since its first wait it fails.
    job_max_wait_hours: float = Field(default=24.0, gt=0)
    claude_max_turns: int = 8
    # Keyframes are resized (longest side) before Claude may read them; at most this many.
    claude_image_max_px: int = 768
    claude_max_images: int = 24
    # Planning (vian_studio.planning.service). Pillar mix (Spec §8.4): trend is never automatic.
    pillar_weight_food_craving: float = 0.65
    pillar_weight_brand_story: float = 0.35
    # Seed for the pillar tie-break / voice-over draw; None -> nondeterministic.
    planning_seed: int | None = None
    planning_history_size: int = 20
    planning_concept_count: int = 3
    planning_shortlist_max: int = 60
    # Shortlist shaping (planning/shortlist.py): a source's best N scenes lead the shortlist;
    # scenes closer than the epsilon in score are shuffled with a per-draft seed.
    planning_source_cap: int = 6
    planning_tie_epsilon: float = 0.02
    # "Mới + cũ": score bonus of a new clip's scenes and their guaranteed share of the shortlist.
    planning_fresh_boost: float = 0.1
    planning_fresh_share: float = 0.4
    # A concept whose retrieval finds fewer eligible scenes than this is dropped (Spec §8.4.4).
    planning_min_scenes_per_concept: int = 8
    planning_feedback_limit: int = 10
    # Video formats (planning/formats.py): how many formats "Để AI chọn" offers Claude.
    planning_format_candidates: int = 3
    # Anti-repetition: drafts shown to Claude, drafts a new one is compared with, and the
    # largest share of its scenes it may take from one of them (else one repair, then a warning).
    planning_recent_timelines: int = 8
    planning_overlap_window: int = 5
    planning_overlap_max: float = 0.5
    # The planner answers with the compact timeline (beats are role/clips/description, no clip
    # start times or duration target; planning/derive.py fills them in). Off: today's answer.
    # Env VIAN_PLANNING_COMPACT_ANSWER; ai_runs.prompt_version then ends with "+compact".
    planning_compact_answer: bool = False
    # Share of drafts that may use a voice-over (Spec §1.1: about 25%).
    voiceover_draft_share: float = 0.25
    brand_brief: str = (
        "Nhà hàng Vị An (Hà Nội) phục vụ cơm Việt: mâm cơm gia đình, cảm giác như ở nhà, "
        "sự an yên và lòng hiếu khách. Video không bán hàng trực tiếp, không chạy trend; "
        "giọng ấm áp, gần gũi, không quảng cáo quá mức."
    )
    # Zone staff read clock times in (job-runner wait notices); this PC's zone as a fallback.
    schedule_timezone: str = "Asia/Ho_Chi_Minh"
    # Safe cleanup (vian_studio.jobs.maintenance): only derived files older than these go.
    retention_proxy_days: int = Field(default=14, ge=1)
    retention_temp_hours: int = Field(default=24, ge=1)
    retention_rejected_render_days: int = Field(default=30, ge=1)
    retention_inbox_days: int = Field(default=7, ge=1)
    # Dangling embedding rows / orphan vector files younger than this are left (may be in flight).
    retention_orphan_hours: int = Field(default=24, ge=1)
    # Built web UI (`pnpm build` in apps/web) served by the API at `/`. None -> `apps/web/out` of
    # this repository; a missing directory simply means the API runs without the UI.
    web_root: Path | None = None

    @field_validator("data_root")
    @classmethod
    def _anchor_data_root(cls, value: Path) -> Path:
        """A relative data root (`./data`) means "inside the repository", not "next to the cwd"."""
        return value if value.is_absolute() else REPO_ROOT / value

    @field_validator("database_url")
    @classmethod
    def _anchor_sqlite_file(cls, url: str) -> str:
        """`sqlite:///./data/vian.db` -> the same file below the repository root."""
        if not url.startswith(_SQLITE_PREFIX):
            return url
        path, sep, query = url[len(_SQLITE_PREFIX) :].partition("?")
        if not path or path == ":memory:" or Path(path).is_absolute():
            return url
        return f"{_SQLITE_PREFIX}{(REPO_ROOT / path).as_posix()}{sep}{query}"

    @field_validator("web_root", mode="before")
    @classmethod
    def _blank_dir_is_default(cls, value: object) -> object:
        """`VIAN_WEB_ROOT=` (as in .env.example) means "use the default"."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("claude_cli_path", "render_font_path", mode="before")
    @classmethod
    def _blank_path_is_none(cls, value: object) -> object:
        """`VIAN_CLAUDE_CLI_PATH=` (as in .env.example) means "find it on PATH"."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("schedule_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        resolve_timezone(value)
        return value

    @field_validator("render_music_asset_id", mode="before")
    @classmethod
    def _blank_music_id_is_none(cls, value: object) -> object:
        """`VIAN_RENDER_MUSIC_ASSET_ID=` (as in .env.example) means "no default music"."""
        if isinstance(value, str):
            return value.strip() or None
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


_RESERVED_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{n}" for n in range(1, 10)}
    | {f"LPT{n}" for n in range(1, 10)}
    # Windows also reserves the superscript digits (COM¹, LPT², ...).
    | {f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "¹²³"}
)


def _refuse_windows_tricks(relative_path: str) -> None:
    """Refuse alternate data streams (`file:stream`), drive-relative paths, reserved device
    names (CON, NUL.txt, COM1...) and segments ending in a dot or a space: Windows resolves
    them to something other than the file the name suggests. The checks run on every OS so a
    data root copied between machines behaves the same."""
    parsed = PureWindowsPath(relative_path)
    if parsed.anchor and not parsed.root:
        raise UnsafePathError(f"Drive-relative path is not allowed: {relative_path!r}")
    segments = parsed.parts[1:] if parsed.anchor else parsed.parts
    for segment in segments:
        if segment in {".", ".."}:
            continue
        if ":" in segment:
            raise UnsafePathError(f"Alternate data stream is not allowed: {relative_path!r}")
        if segment.endswith((".", " ")):
            raise UnsafePathError(f"Segment ends with a dot or space: {relative_path!r}")
        if segment.split(".", 1)[0].strip().upper() in _RESERVED_DEVICE_NAMES:
            raise UnsafePathError(f"Reserved device name is not allowed: {relative_path!r}")


def resolve_under_data_root(relative_path: str, *, settings: Settings | None = None) -> Path:
    """Canonicalize `relative_path` and require it to be a descendant of `data_root`."""
    _refuse_windows_tricks(relative_path)
    active = settings or get_settings()
    root = active.data_root.resolve()
    candidate = (root / relative_path).resolve()
    if candidate == root or not candidate.is_relative_to(root):
        raise UnsafePathError(f"Path escapes data root: {relative_path!r}")
    return candidate


def resolve_web_root(settings: Settings | None = None) -> Path:
    """The built web UI directory; the default is `apps/web/out` of this repository."""
    active = settings or get_settings()
    if active.web_root is not None:
        return active.web_root.resolve()
    return (Path(__file__).resolve().parents[4] / "apps" / "web" / "out").resolve()
