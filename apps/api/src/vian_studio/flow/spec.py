"""A Google Flow work package (phase B, W1): what staff or an agent need to make ONE missing shot
with Flow, and nothing that makes it by itself.

Flow runs in the owner's own Chrome session (a person signs in and saves the file), so the app
only prepares the package: the prompt, the two REAL frames (start and end, taken from scenes of the
library), the cost and the owner's agreement. Nothing here logs in, clicks or spends a turn.

Rules this module keeps, each with a test:
- no package without the agreement to the cost ("10 lượt mỗi lần tạo");
- the prompt comes only from the situation templates (`templates.py`): the dish name is a verified
  menu name or absent, and no free text of staff or of an AI is put in it, so no dish or scene is
  made up;
- the balance of turns is "Thiếu ở nguồn": Flow shows no balance the app can read.
"""

import re
import shutil
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from vian_studio.config import DEFAULT_FLOW_PLACE
from vian_studio.flow.templates import GENERAL_RULES, SITUATIONS, Situation

__all__ = [
    "BALANCE_NOTE",
    "COST_CREDITS",
    "COST_LABEL",
    "FLOW_JOBS_KEY",
    "PACKAGE_DIR",
    "FlowFrame",
    "FlowJob",
    "FlowSpecError",
    "build_flow_job",
    "build_prompt",
    "job_data",
    "match_verified_dish",
    "situation_of",
]

COST_CREDITS = 10  # measured: one Veo 3.1 - Lite video (dieu-phoi/flow-thu/STATUS-flow-1.md)
COST_LABEL = f"{COST_CREDITS} lượt mỗi lần tạo"
BALANCE_NOTE = "Thiếu ở nguồn"  # Flow shows no balance the app can read
MODEL_NAME = "Veo 3.1 - Lite"
ASPECT_RATIO = "9:16"
PACKAGE_DIR = "flow-jobs"  # under the data root: one folder per package
FLOW_JOBS_KEY = "flow_jobs"  # `Concept.data` key holding an idea's packages

OWNER_STEPS: tuple[str, ...] = (
    "Mở Google Flow trong Chrome của bạn và đăng nhập (ứng dụng không tự đăng nhập).",
    "Tải lên hai ảnh trong thư mục gói: ảnh khung đầu trước, ảnh khung cuối sau.",
    f"Chọn {MODEL_NAME}, tỉ lệ {ASPECT_RATIO}, mỗi lần tạo 1 video.",
    "Dán lời lệnh trong tệp prompt.txt, kèm hai ảnh vừa tải lên.",
    f"Flow hỏi xác nhận {COST_CREDITS} lượt: chỉ đồng ý một lần cho mỗi gói, không bấm tạo lại.",
    "Tải bản 720p về và tự lưu vào máy: ứng dụng không tự tải giúp.",
)
WARNINGS: tuple[str, ...] = (
    "Video Flow trả về có tiếng, không tắt được: tiếng sẽ bị cắt khi nhập vào kho.",
    'Video có chữ nhỏ mờ "Veo" ở góc dưới bên phải.',
    f"Số lượt còn lại của tài khoản: {BALANCE_NOTE}.",
    "Clip Flow là cảnh do AI tạo, không phải cảnh thật của quán: không dùng để nói về món.",
)

# waiting_owner: prepared, the owner runs it in Flow; imported: the owner's file came back as a
# new source clip (`source_id`); cancelled: "Bỏ qua".
JobStatus = Literal["waiting_owner", "imported", "cancelled"]


class FlowSpecError(ValueError):
    """The package cannot be made; the message is in Vietnamese and safe to show."""


def situation_of(key: str) -> Situation:
    for situation in SITUATIONS:
        if situation.key == key:
            return situation
    raise FlowSpecError("Tình huống Flow này không có trong danh sách.")


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def match_verified_dish(name: str, menu: Mapping[str, Sequence[str]]) -> str:
    """The canonical name of the verified menu dish `name` (or one of its aliases) stands for.
    `menu` maps each verified canonical name to its aliases. A name the menu lacks is refused:
    a dish is never made up for a prompt."""
    wanted = _norm(name)
    for canonical, aliases in menu.items():
        if wanted in {_norm(canonical), *(_norm(alias) for alias in aliases)}:
            return canonical
    raise FlowSpecError(
        "Món này chưa có trong thực đơn đã xác minh nên không đưa vào lời lệnh. "
        "Hãy bỏ trống ô món hoặc xác nhận món trước."
    )


def build_prompt(situation_key: str, dish: str | None, place: str = DEFAULT_FLOW_PLACE) -> str:
    """The text pasted into Flow: the general rules, then the situation, with `[DISH]` filled by a
    verified dish name (or by "the dish" when none), `[DETAIL]` by the situation's default and
    `[PLACE]` by `place` (from the configuration, "the restaurant" by default)."""
    situation = situation_of(situation_key)
    text = f"{GENERAL_RULES}\n\n{situation.prompt}"
    text = (
        text.replace("[DISH_ANY]", dish or "dish")
        .replace("[DISH]", dish or "the dish")
        .replace("[DETAIL]", situation.default_detail)
        .replace("[PLACE]", place)
    )
    leftover = re.search(r"\[[A-Z_]+\]", text)
    if leftover is not None:  # a template with an unknown slot must never reach Flow
        raise FlowSpecError("Lời lệnh Flow còn chỗ trống chưa điền.")
    return text


class FlowFrame(BaseModel):
    """One real picture: the n-th keyframe (1-based) of a scene in the library, and the file it
    was copied to inside the package."""

    model_config = ConfigDict(extra="forbid")

    scene_id: uuid.UUID
    keyframe: Annotated[int, Field(ge=1)]
    file: str | None = None


class FlowJob(BaseModel):
    """The package, as stored in `Concept.data["flow_jobs"]` and written to `spec.json`."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    concept_id: uuid.UUID
    shot_index: int
    shot_description: str  # the missing shot in the idea's own words
    situation: str
    situation_label: str
    dish: str | None = None  # a verified menu name, or none
    prompt: str
    prompt_seconds: int
    start: FlowFrame
    end: FlowFrame
    model: str = MODEL_NAME
    aspect_ratio: str = ASPECT_RATIO
    cost_credits: int = COST_CREDITS
    cost_label: str = COST_LABEL
    cost_confirmed: bool
    balance: str = BALANCE_NOTE
    status: JobStatus = "waiting_owner"
    source_id: uuid.UUID | None = None  # the clip it became, once imported
    # A package for a place in a video (W3), not for a missing shot of an idea: the script it is
    # for, the place (0-based, as `insert_scene` counts) the clip goes, and the scenes of the clip
    # once it was put there. Left out of the JSON when unset, so a package of a missing shot keeps
    # exactly the bytes it always had.
    timeline_id: uuid.UUID | None = None
    insert_at: Annotated[int, Field(ge=0)] | None = None
    inserted: list[str] | None = None
    folder: str | None = None  # under the data root
    owner_steps: list[str] = Field(default_factory=lambda: list(OWNER_STEPS))
    warnings: list[str] = Field(default_factory=lambda: list(WARNINGS))
    created_at: datetime
    created_by: str


_PLACE_FIELDS = ("timeline_id", "insert_at", "inserted")


def job_data(job: FlowJob) -> dict[str, Any]:
    """The package as stored (`Concept.data`) and written (`spec.json`): a package of a missing
    shot has none of the three place fields and keeps exactly the keys it always had."""
    return job.model_dump(mode="json", exclude=_unset_place_fields(job))


def _unset_place_fields(job: FlowJob) -> set[str]:
    return {key for key in _PLACE_FIELDS if getattr(job, key) is None}


def build_flow_job(
    *,
    job_id: uuid.UUID,
    concept_id: uuid.UUID,
    shot_index: int,
    shot_description: str,
    situation: str,
    dish: str | None,
    menu: Mapping[str, Sequence[str]],
    start: FlowFrame,
    end: FlowFrame,
    confirm_cost: bool,
    created_at: datetime,
    created_by: str,
    place: str = DEFAULT_FLOW_PLACE,
    timeline_id: uuid.UUID | None = None,
    insert_at: int | None = None,
) -> FlowJob:
    """The package for one missing shot. Refuses (so nothing is made) without the agreement to the
    cost, with the same picture as start and end, or with a dish the verified menu lacks."""
    if not confirm_cost:
        raise FlowSpecError(
            f"Tạo bằng AI Flow tốn {COST_LABEL}: chỉ chuẩn bị gói khi bạn đồng ý dùng lượt."
        )
    if (start.scene_id, start.keyframe) == (end.scene_id, end.keyframe):
        raise FlowSpecError("Khung đầu và khung cuối phải là hai ảnh khác nhau.")
    chosen = match_verified_dish(dish, menu) if dish and dish.strip() else None
    kind = situation_of(situation)
    return FlowJob(
        id=job_id,
        concept_id=concept_id,
        shot_index=shot_index,
        shot_description=shot_description,
        situation=kind.key,
        situation_label=kind.label,
        dish=chosen,
        prompt=build_prompt(kind.key, chosen, place),
        prompt_seconds=kind.seconds,
        start=start,
        end=end,
        cost_confirmed=True,
        timeline_id=timeline_id,
        insert_at=insert_at,
        created_at=created_at,
        created_by=created_by,
    )


def package_folder(job_id: uuid.UUID) -> str:
    """Where the package lives, relative to the data root."""
    return f"{PACKAGE_DIR}/{job_id}"


def write_package(data_root: Path, job: FlowJob, start_file: Path, end_file: Path) -> FlowJob:
    """Write the package folder: the two real frames (copied, never moved), `prompt.txt` and
    `spec.json`. Returns the job with `folder` and the frame file names filled in."""
    folder = package_folder(job.id)
    target = data_root / folder
    target.mkdir(parents=True, exist_ok=False)
    try:
        start_name = f"start{start_file.suffix.lower()}"
        end_name = f"end{end_file.suffix.lower()}"
        shutil.copyfile(start_file, target / start_name)
        shutil.copyfile(end_file, target / end_name)
        written = job.model_copy(
            update={
                "folder": folder,
                "start": job.start.model_copy(update={"file": start_name}),
                "end": job.end.model_copy(update={"file": end_name}),
            }
        )
        (target / "prompt.txt").write_text(written.prompt + "\n", encoding="utf-8")
        (target / "spec.json").write_text(
            written.model_dump_json(indent=2, exclude=_unset_place_fields(written)) + "\n",
            encoding="utf-8",
        )
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return written
