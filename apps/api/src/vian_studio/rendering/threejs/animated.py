"""The animated scenes: six templates the studio draws itself (Three.js stage) as a 9:16 clip for a
missing shot (phase B, J4).

A template is a plan (`AnimatedPlan`): the template id, the length, the lines of text a card shows
and the library pictures a carousel flies past. The plan holds NOTHING typed by a person or an AI:
the words come from the verified menu and the restaurant's saved details (`sources/animated.py`
builds them and refuses when a source is missing), and every line passes the banned-word filter
here, once more, before a page ever sees it.

`render_animated` draws a plan to ONE mp4 with `ThreeJsStage` (the page `card`, or the approved
`logo3d` / `carousel`). The clip is then imported as a source clip made by the studio
(`source_videos.origin = "animated"`): it carries a label, it never names a dish.
"""

from __future__ import annotations

import math
import random
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageChops

from vian_studio.domain.errors import VianError
from vian_studio.planning.display_text import find_banned_words
from vian_studio.rendering.threejs.graph import LOGO_FADE_MS, LOGO_LOW_WIDTH
from vian_studio.rendering.threejs.stage import StageJob, StageResult, ThreeJsStage

__all__ = [
    "FPS",
    "SECONDS",
    "TEMPLATES",
    "AnimatedPlan",
    "AnimatedPlanError",
    "AnimatedTemplate",
    "CardLine",
    "ImageRef",
    "TemplateInfo",
    "reading_seconds",
    "render_animated",
    "template_info",
]

FPS = 30
SECONDS: tuple[int, ...] = (2, 3, 5)
WIDTH, HEIGHT = 1080, 1920
MAX_LINES = 7
MIN_SECONDS, MAX_SECONDS = 2, 12  # a request names 2/3/5; a long card is lengthened to be read
MS_PER_WORD = 300  # a card stays up at least this long for each of its words ...
MIN_READ_SECONDS = 3  # ... and never shorter than this
IN_OUT_SECONDS = 0.8  # lines come in one by one and the card fades out: not reading time
PLACE_CARD_WIDTH = 740  # px: leaves 170 px at each side (the buttons of the app sit at the right)
MAX_LINE_CHARS = 90
CAROUSEL_CARDS = 4  # the page flies past exactly four pictures; fewer are repeated in order
MIN_CAROUSEL_IMAGES = 2
LOGO_APPROVED_FRAMES = 84  # the length the logo page was approved at; shorter clips compress it
LOGO_Y = 60  # px up from the frame's middle: out of the upper third (J2's "away from the top")
LOGO_IN0, LOGO_IN1, LOGO_SWEEP0, LOGO_SWEEP1 = -3, 34, 36, 66  # frames; the logo shows at frame 0
FONT_URL = "/assets/fonts/BeVietnamPro-ExtraBold.ttf"
ROLES = ("brand", "title", "sub", "small", "label", "body", "accent")


class AnimatedPlanError(VianError):
    """The plan is not one the studio may draw (a bad template, length, line or picture)."""


class AnimatedTemplate(StrEnum):
    DISH_TITLE = "dish_title"  # the dish's name, a dish of the verified menu
    LOGO = "logo3d"  # the "VỊ AN" logo, 3D
    DISH_CAROUSEL = "dish_carousel"  # real pictures of the dish from the library
    PRICE_CARD = "price_card"  # the menu's own price, only when the menu has one
    PLACE_CARD = "place_card"  # address and hotline from the restaurant's saved details
    INTRO_CARD = "intro_card"  # the restaurant's name


@dataclass(frozen=True)
class TemplateInfo:
    id: AnimatedTemplate
    label: str
    note: str  # what it needs, in words staff read
    needs_dish: bool


TEMPLATES: tuple[TemplateInfo, ...] = (
    TemplateInfo(
        AnimatedTemplate.DISH_TITLE,
        "Thẻ tên món",
        "Chữ lớn tên món, chỉ với món có trong thực đơn đã xác nhận.",
        True,
    ),
    TemplateInfo(
        AnimatedTemplate.LOGO,
        "Logo Vị An 3D",
        "Logo quán xoay nổi trên nền tối.",
        False,
    ),
    TemplateInfo(
        AnimatedTemplate.DISH_CAROUSEL,
        "Ảnh món bay 3D",
        "Ảnh thật của món trong kho bay qua màn hình; cần ít nhất hai cảnh đã xác nhận món.",
        True,
    ),
    TemplateInfo(
        AnimatedTemplate.PRICE_CARD,
        "Thẻ giá",
        "Giá ghi đúng như thực đơn đã xác nhận; món không có giá thì không có thẻ.",
        True,
    ),
    TemplateInfo(
        AnimatedTemplate.PLACE_CARD,
        "Thẻ địa chỉ quán",
        "Địa chỉ và hotline lấy từ Cài đặt > Thông tin nhà hàng.",
        False,
    ),
    TemplateInfo(
        AnimatedTemplate.INTRO_CARD,
        "Thẻ mở đầu",
        "Tên quán trên nền tối, dùng làm cảnh mở đầu.",
        False,
    ),
)


def template_info(template: str) -> TemplateInfo:
    for info in TEMPLATES:
        if info.id.value == template:
            return info
    raise AnimatedPlanError("Mẫu hoạt hoạ này không có.")


@dataclass(frozen=True)
class CardLine:
    text: str
    role: Literal["brand", "title", "sub", "small", "label", "body", "accent"]


@dataclass(frozen=True)
class ImageRef:
    """One picture of the library: the n-th keyframe (1-based) of a scene."""

    scene_id: str
    keyframe: int


@dataclass(frozen=True)
class AnimatedPlan:
    template: AnimatedTemplate
    seconds: int
    lines: tuple[CardLine, ...] = ()
    images: tuple[ImageRef, ...] = ()
    dish: str | None = None

    def __post_init__(self) -> None:
        if not MIN_SECONDS <= self.seconds <= MAX_SECONDS:
            raise AnimatedPlanError("Độ dài cảnh hoạt hoạ phải từ 2 đến 12 giây.")
        if len(self.lines) > MAX_LINES:
            raise AnimatedPlanError("Thẻ chữ có quá nhiều dòng.")
        for line in self.lines:
            text = line.text.strip()
            if not text or len(text) > MAX_LINE_CHARS or line.role not in ROLES:
                raise AnimatedPlanError("Một dòng chữ của thẻ không hợp lệ.")
            if find_banned_words(text):
                raise AnimatedPlanError("Thẻ có chữ không được phép hiện trong video.")
        uses_lines = self.template not in (AnimatedTemplate.LOGO, AnimatedTemplate.DISH_CAROUSEL)
        if uses_lines and not self.lines:
            raise AnimatedPlanError("Thẻ chữ này chưa có nội dung.")
        if self.template is AnimatedTemplate.DISH_CAROUSEL and len(self.images) < (
            MIN_CAROUSEL_IMAGES
        ):
            raise AnimatedPlanError("Cần ít nhất hai ảnh món trong kho để làm cảnh ảnh bay.")

    @property
    def frames(self) -> int:
        return self.seconds * FPS

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"template": self.template.value, "seconds": self.seconds}
        if self.lines:
            data["lines"] = [{"text": line.text, "role": line.role} for line in self.lines]
        if self.images:
            data["images"] = [
                {"scene_id": image.scene_id, "keyframe": image.keyframe} for image in self.images
            ]
        if self.dish:
            data["dish"] = self.dish
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> AnimatedPlan:
        """The plan a job payload holds, checked again (a payload is data, never trusted)."""
        try:
            lines = tuple(
                CardLine(str(item["text"]), item["role"]) for item in data.get("lines") or ()
            )
            images = tuple(
                ImageRef(str(item["scene_id"]), int(item["keyframe"]))
                for item in data.get("images") or ()
            )
            dish = data.get("dish")
            return cls(
                AnimatedTemplate(data["template"]),
                int(data["seconds"]),
                lines,
                images,
                str(dish) if dish else None,
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, AnimatedPlanError):
                raise
            raise AnimatedPlanError("Thông tin cảnh hoạt hoạ không đọc được.") from exc


def reading_seconds(lines: Sequence[CardLine]) -> int:
    """How long a text card must last to be read: 300 ms for each word plus the time the lines
    take to come in and go out, rounded up, and never under 3 s."""
    words = sum(len(line.text.split()) for line in lines)
    needed = math.ceil(words * MS_PER_WORD / 1000 + IN_OUT_SECONDS)
    return min(MAX_SECONDS, max(MIN_READ_SECONDS, needed))


# ---------------------------------------------------------------------------------- drawing


def _backdrop(path: Path) -> None:
    """The warm dark backdrop of the logo (and the same colours as the text card's)."""
    small = Image.new("RGB", (54, 96))
    centre = (27.0, 44.0)
    for y in range(96):
        for x in range(54):
            r = (((x - centre[0]) / 27.0) ** 2 + (((y - centre[1]) / 96.0) * 1.6) ** 2) ** 0.5
            k = min(1.0, r / 0.78)
            k = k * k * (3 - 2 * k)
            small.putpixel(
                (x, y),
                (round(42 - 33 * k), round(21 - 17 * k), round(9 - 7 * k)),
            )
    base = small.resize((WIDTH, HEIGHT), Image.Resampling.BICUBIC)
    # a little noise (about +-3 levels) so the dark gradient does not show rings (banding)
    grain = random.Random(7).randbytes(WIDTH * HEIGHT)
    noise = Image.frombytes("L", (WIDTH, HEIGHT), grain).point(lambda v: 125 + v * 7 // 256)
    ImageChops.add(base, noise.convert("RGB"), 1, -128).save(path, "JPEG", quality=95)


def _card_picture(source: Path, target: Path) -> None:
    """A library keyframe as a 9:16 card picture (centred crop), for the carousel."""
    with Image.open(source) as opened:
        picture = opened.convert("RGB")
    want = WIDTH / HEIGHT
    width, height = picture.size
    if width / height > want:
        crop = round(height * want)
        box = ((width - crop) // 2, 0, (width - crop) // 2 + crop, height)
    else:
        crop = round(width / want)
        box = (0, (height - crop) // 2, width, (height - crop) // 2 + crop)
    picture.crop(box).resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(
        target, "JPEG", quality=92
    )


def render_animated(
    stage: ThreeJsStage,
    plan: AnimatedPlan,
    out: Path,
    *,
    images: Sequence[Path] = (),
) -> StageResult:
    """Draw `plan` to the mp4 `out` (1080x1920, 30 fps, no sound). `images` are the files of
    `plan.images` in the same order (the carousel only). Nothing is left behind on a failure."""
    frames = plan.frames
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".animated-", dir=out.parent) as raw:
        work = Path(raw)
        effect: str
        params: dict[str, Any]
        if plan.template is AnimatedTemplate.LOGO:
            effect = "logo3d"
            (work / "A").mkdir()
            _backdrop(work / "A" / "f0001.jpg")
            scale = min(1.0, frames / LOGO_APPROVED_FRAMES)
            fade = max(1, round(LOGO_FADE_MS * FPS / 1000))
            # The logo as J2 left it: 560 px wide, away from the upper third (its centre a little
            # above the frame's middle), no dark shade over the top, a fade out over the last
            # 0.3 s. It is already turning in at frame 0 (no empty half second); a short clip
            # compresses the timing, it does not cut it.
            params = {
                "aDir": "/work/A",
                "aCount": 1,
                "y": LOGO_Y,
                "width": LOGO_LOW_WIDTH,
                "shade": 0,
                "tIn0": round(LOGO_IN0 * scale),
                "tIn1": round(LOGO_IN1 * scale),
                "sweep0": round(LOGO_SWEEP0 * scale),
                "sweep1": round(LOGO_SWEEP1 * scale),
                "fadeFrom": frames - fade,
                "fadeLen": fade,
            }
        elif plan.template is AnimatedTemplate.DISH_CAROUSEL:
            effect = "carousel"
            if len(images) != len(plan.images) or len(images) < MIN_CAROUSEL_IMAGES:
                raise AnimatedPlanError("Thiếu ảnh món để làm cảnh ảnh bay.")
            (work / "cards").mkdir()
            count = len(images)
            for number in range(CAROUSEL_CARDS):
                # the last card (the one that fills the screen) is the plan's last picture, the
                # best one; the others go back from it, round and round when there are few
                picture = images[(count - 1 - (CAROUSEL_CARDS - 1 - number)) % count]
                _card_picture(picture, work / "cards" / f"card{number + 1}.jpg")
            params = {"dir": "/work/cards"}
        else:
            effect = "card"
            params = {"lines": [{"text": line.text, "role": line.role} for line in plan.lines]}
            if plan.template is AnimatedTemplate.PLACE_CARD:
                params["maxWidth"] = PLACE_CARD_WIDTH
        return stage.render(
            StageJob(
                effect=effect,
                work_dir=work,
                out=out,
                params=params,
                frames=frames,
                width=WIDTH,
                height=HEIGHT,
                fps=FPS,
            )
        )
