"""Animated scenes for a missing shot (phase B, J4): what each template may say, and the job that
draws it and imports it as a source clip.

Nothing is made up. A template is offered for a dish only when the verified menu names it (title),
the menu prints a price for it (price card), or the library holds at least two real scenes the
owner confirmed for it (picture carousel); the address card needs the restaurant details saved in
Cài đặt; whatever is missing is reported as "Thiếu ở nguồn" and the template is not offered. The
words of a card are the menu's and the restaurant's own, never typed in a request.

The drawn clip is imported like any clip with `origin = "animated"`: the sound is cut (there is
none), it carries the label "Cảnh hoạt hoạ do máy dựng" and it is never evidence of a dish
(`intelligence/dish_labels.py`, whatever the card says). Asked for an idea (`concept_id`), the
idea's library check runs again once the clip is indexed (`flow/intake.py`), as for a Flow clip.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.brand.restaurant import load_restaurant_info
from vian_studio.brand.restaurant import short_branch_name as _short_name
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import EvidenceStatus, SourceOrigin
from vian_studio.domain.errors import VianError
from vian_studio.intelligence.eligibility import READY_SOURCE_STATUSES, eligible_scene_clause
from vian_studio.intelligence.scene_dishes import verified_dishes_by_scene
from vian_studio.intelligence.text import dish_key
from vian_studio.jobs.schemas import JobContext, JobError
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.models import DishLabel, Scene, SourceVideo
from vian_studio.rendering.threejs.animated import (
    TEMPLATES,
    AnimatedPlan,
    AnimatedPlanError,
    AnimatedTemplate,
    CardLine,
    ImageRef,
    reading_seconds,
    template_info,
)
from vian_studio.repositories import BrandSnapshotRepository
from vian_studio.sources import scene_frames
from vian_studio.sources.animated_exclusions import load_exclusions
from vian_studio.sources.frame_text import (
    frame_has_text,
    frame_ocr,
    heavy_text,
    keyframe_size_lookup,
)
from vian_studio.sources.origin import origin_label
from vian_studio.sources.storage import INBOX_VIDEO

__all__ = [
    "AnimatedSources",
    "AnimatedUnavailableError",
    "DishFacts",
    "TemplateOption",
    "build_plan",
    "caption_of",
    "load_sources",
    "make_animated_clip",
    "options_of",
]

logger = logging.getLogger(__name__)

CAROUSEL_PICTURES = 4  # cards the page flies past
MIN_CLEAN = 2  # pictures a carousel needs after the frame check
CANDIDATES = 8  # scenes kept in the plan, so a card with text in its frame can be replaced
SHOWN_SCENES = 12  # scenes listed per dish for the web's cards
MIN_STEADY_MS = 1500  # a shorter scene is a flash: its frame is more likely a blur
FRAME_CACHE = "cache/animated/frames"  # under the data root: full-size frames of the source clips
THOUSAND_UNIT = "nghìn đồng"  # the only unit the menu file is read in; any other: no price card
NOT_IN_SOURCE = "Thiếu ở nguồn"


class AnimatedUnavailableError(AnimatedPlanError):
    """The template cannot be made from what the studio holds (the message says what is missing)."""


@dataclass(frozen=True)
class DishFacts:
    """What the studio knows of one verified menu dish."""

    name: str
    category: str | None = None
    price_lines: tuple[str, ...] = ()  # "Vừa 170.000đ", ... as the menu prints them
    vat_note: str | None = None
    # the scenes a carousel may use, best LAST: up to CANDIDATES (the drawing keeps the first four
    # that pass the check of the cut frame, from the best backwards)
    images: tuple[ImageRef, ...] = ()
    # every scene that qualifies, best first, with those the owner took out (for the web's cards)
    scenes: tuple[CandidateScene, ...] = ()


@dataclass(frozen=True)
class CandidateScene:
    scene_id: str
    keyframe: int  # the 1-based keyframe the card shows as its thumbnail
    excluded: bool = False


@dataclass(frozen=True)
class AnimatedSources:
    restaurant: str | None = None
    branches: tuple[tuple[str, str], ...] = ()  # (short name, address) from the saved details
    hotline: str | None = None
    dishes: Mapping[str, DishFacts] = field(default_factory=dict)  # verified dishes by name


@dataclass(frozen=True)
class TemplateOption:
    id: str
    label: str
    note: str
    needs_dish: bool
    available: bool
    reason: str | None  # why not, when it is not available
    dishes: tuple[str, ...]  # the dishes it can be made for (dish templates)


# ---------------------------------------------------------------------------------- reading


def _price_text(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return f"{value * 1000:,}".replace(",", ".") + "đ"


def _price_lines(details: Mapping[str, Any]) -> tuple[str, ...]:
    single = _price_text(details.get("price"))
    if single is not None:
        return (single,)
    big, small = _price_text(details.get("price_vua")), _price_text(details.get("price_nho"))
    if big is not None and small is not None:
        return (f"Vừa {big}", f"Nhỏ {small}")
    return ()


def _menu_facts(
    session: Session,
) -> tuple[str | None, dict[str, tuple[str | None, tuple[str, ...], str | None]]]:
    """(restaurant name of the menu file, {verified dish: (category, price lines, VAT note)})."""
    repo = BrandSnapshotRepository(session)
    approved = repo.list_approved()
    verified = {
        item.canonical_name
        for item in repo.approved_menu_items()
        if item.status is EvidenceStatus.VERIFIED
    }
    data = approved[0].extracted_data if len(approved) == 1 else {}
    data = data if isinstance(data, dict) else {}
    restaurant = data.get("restaurant")
    entries = {
        dish_key(str(entry.get("name"))): entry
        for entry in data.get("entries") or ()
        if isinstance(entry, dict) and entry.get("name")
    }
    unit_ok = data.get("currency_unit") == THOUSAND_UNIT
    vat = data.get("vat_included")
    out: dict[str, tuple[str | None, tuple[str, ...], str | None]] = {}
    for name in sorted(verified):
        entry = entries.get(dish_key(name), {})
        details = entry.get("details")
        category = entry.get("category")
        prices = _price_lines(details) if unit_ok and isinstance(details, dict) else ()
        note = "Giá chưa gồm VAT" if prices and vat is False else None
        usable = bool(prices) and isinstance(
            vat, bool
        )  # a price without its VAT status is not shown
        out[name] = (
            category if isinstance(category, str) and category.strip() else None,
            prices if usable else (),
            note,
        )
    return (restaurant.strip() if isinstance(restaurant, str) and restaurant.strip() else None), out


def _has_any_text(ocr: object) -> bool:
    return isinstance(ocr, list) and any(
        isinstance(span, dict) and str(span.get("text", "")).strip() for span in ocr
    )


def _confirmed_images(
    session: Session,
    resolver: EvidenceResolver,
    settings: Settings,
    excluded: frozenset[str] = frozenset(),
) -> dict[str, tuple[tuple[ImageRef, ...], tuple[CandidateScene, ...]]]:
    """dish -> the pictures a carousel of that dish may show: REAL scenes whose verified dishes
    (the same measure a claim gets: the owner's "Xác nhận món", Báo sai applied) include that very
    dish, with no text burned in that the OCR rule blocks. A scene alone on the dish and without
    any text comes first, a scene of 1.5 s or more before a flash of a shot; clips are spread (one
    scene each, then a second...). A clip an AI or an animation made never counts. The best
    picture comes LAST (the card that fills the screen). Scenes in `excluded` (taken out by the
    owner) stay in the list of scenes, marked, but never in the pictures."""
    labelled_scenes = select(DishLabel.scene_id).where(DishLabel.scene_id.is_not(None))
    labelled_clips = select(DishLabel.source_video_id).where(DishLabel.source_video_id.is_not(None))
    rows = session.execute(
        select(
            Scene.id,
            Scene.source_video_id,
            Scene.keyframes,
            Scene.ocr,
            Scene.start_ms,
            Scene.end_ms,
        )
        .join(SourceVideo, SourceVideo.id == Scene.source_video_id)
        .where(
            eligible_scene_clause(),
            SourceVideo.origin.is_(None),
            SourceVideo.import_status.in_(READY_SOURCE_STATUSES),
            Scene.id.in_(labelled_scenes) | Scene.source_video_id.in_(labelled_clips),
        )
        .order_by(SourceVideo.created_at, SourceVideo.id, Scene.start_ms, Scene.id)
    ).all()
    rows = [row for row in rows if row[2]]
    if not rows:
        return {}
    verified = verified_dishes_by_scene(session, resolver, [row[0] for row in rows])
    sizes: dict[str, tuple[int, int] | None] = {}
    size_of = keyframe_size_lookup(settings, sizes)
    # dish -> clip -> [(rank, scene id, keyframes)]
    per_dish: dict[str, dict[uuid.UUID, list[tuple[tuple[int, int, int], uuid.UUID, int]]]] = {}
    for scene_id, source_id, keyframes, ocr, start_ms, end_ms in rows:
        dishes = verified.get(scene_id) or []
        if not dishes or heavy_text(ocr, size_of):
            continue
        rank = 1 if _has_any_text(ocr) else 0
        for dish in dishes:
            per_dish.setdefault(dish, {}).setdefault(source_id, []).append(
                (
                    (
                        rank,
                        0 if len(dishes) == 1 else 1,
                        0 if end_ms - start_ms >= MIN_STEADY_MS else 1,
                    ),
                    scene_id,
                    len(keyframes),
                )
            )
    out: dict[str, tuple[tuple[ImageRef, ...], tuple[CandidateScene, ...]]] = {}
    for dish, clips in per_dish.items():
        every = sorted((item for items in clips.values() for item in items), key=lambda i: i[0])
        scenes = tuple(
            CandidateScene(str(i[1]), (i[2] + 1) // 2, str(i[1]) in excluded)
            for i in every[:SHOWN_SCENES]
        )
        queues = [
            sorted((i for i in items if str(i[1]) not in excluded), key=lambda item: item[0])
            for items in clips.values()
        ]
        queues = [queue for queue in queues if queue]
        queues.sort(key=lambda queue: queue[0][0])  # clips with the cleanest scene first
        picked: list[tuple[tuple[int, int, int], uuid.UUID, int]] = []
        while len(picked) < CANDIDATES and any(queues):
            for queue in queues:
                if queue and len(picked) < CANDIDATES:
                    picked.append(queue.pop(0))
        picked.sort(key=lambda item: item[0], reverse=True)  # the best last
        images = tuple(ImageRef(str(item[1]), (item[2] + 1) // 2) for item in picked)
        out[dish] = (images, scenes)
    return out


def load_sources(
    session: Session, resolver: EvidenceResolver, settings: Settings
) -> AnimatedSources:
    """Everything a template may use, read from the database (nothing is written)."""
    info = load_restaurant_info(session)
    menu_restaurant, facts = _menu_facts(session)
    excluded = load_exclusions(session).get("dish_carousel", frozenset())
    found = _confirmed_images(session, resolver, settings, excluded) if facts else {}
    dishes = {
        name: DishFacts(name, category, prices, note, *found.get(name, ((), ())))
        for name, (category, prices, note) in facts.items()
    }
    name = info.display_name if info is not None else menu_restaurant
    return AnimatedSources(
        restaurant=name,
        branches=tuple((_short_name(b.name), b.address) for b in info.branches[:2]) if info else (),
        hotline=info.hotline if info else None,
        dishes=dishes,
    )


# ---------------------------------------------------------------------------------- plans


def _dish_reason(template: AnimatedTemplate, facts: DishFacts) -> str | None:
    if template is AnimatedTemplate.PRICE_CARD and not facts.price_lines:
        return f"Thực đơn không ghi giá món {facts.name}: {NOT_IN_SOURCE}."
    if template is AnimatedTemplate.DISH_CAROUSEL and len(facts.images) < 2:
        return (
            f"Món {facts.name} mới có {len(facts.images)} cảnh đã xác nhận đúng món và "
            f"không dính chữ, cần ít nhất 2: {NOT_IN_SOURCE}."
        )
    return None


def _global_reason(template: AnimatedTemplate, sources: AnimatedSources) -> str | None:
    if (
        template
        in (
            AnimatedTemplate.DISH_TITLE,
            AnimatedTemplate.PRICE_CARD,
            AnimatedTemplate.DISH_CAROUSEL,
        )
        and not sources.dishes
    ):
        return f"Chưa có thực đơn đã xác nhận: {NOT_IN_SOURCE}."
    if template is AnimatedTemplate.PLACE_CARD and not sources.branches:
        return f"Chưa nhập thông tin nhà hàng trong Cài đặt: {NOT_IN_SOURCE}."
    if template is AnimatedTemplate.INTRO_CARD and not sources.restaurant:
        return f"Chưa có tên quán: {NOT_IN_SOURCE}."
    return None


def options_of(sources: AnimatedSources) -> list[TemplateOption]:
    """The six templates, each with whether it can be made now and for which dishes."""
    out: list[TemplateOption] = []
    for info in TEMPLATES:
        reason = _global_reason(info.id, sources)
        dishes: tuple[str, ...] = ()
        if info.needs_dish and reason is None:
            dishes = tuple(
                name
                for name, facts in sources.dishes.items()
                if _dish_reason(info.id, facts) is None
            )
            if not dishes:
                if info.id is AnimatedTemplate.PRICE_CARD:
                    reason = f"Thực đơn không ghi giá món nào: {NOT_IN_SOURCE}."
                else:
                    reason = (
                        "Chưa món nào có đủ hai cảnh đã xác nhận đúng món và không dính chữ "
                        f"trong kho: {NOT_IN_SOURCE}."
                    )
        out.append(
            TemplateOption(
                info.id.value,
                info.label,
                info.note,
                info.needs_dish,
                reason is None,
                reason,
                dishes,
            )
        )
    return out


def _find_dish(sources: AnimatedSources, dish: str | None) -> DishFacts:
    if not dish or not dish.strip():
        raise AnimatedUnavailableError("Mẫu này cần chọn một món trong thực đơn.")
    wanted = dish_key(dish)
    for name, facts in sources.dishes.items():
        if dish_key(name) == wanted:
            return facts
    raise AnimatedUnavailableError("Món này không có trong thực đơn đã xác nhận.")


def build_plan(
    template: str, seconds: int, dish: str | None, sources: AnimatedSources
) -> AnimatedPlan:
    """The plan for `template`, or `AnimatedUnavailableError` saying what is missing."""
    info = template_info(template)
    reason = _global_reason(info.id, sources)
    if reason is not None:
        raise AnimatedUnavailableError(reason)
    if not info.needs_dish:
        lines: tuple[CardLine, ...] = ()
        if info.id is AnimatedTemplate.PLACE_CARD:
            # the name in gold, each branch's short name in gold and its address in cream, the
            # hotline in a brighter gold: all of it the saved details, nothing added
            built = [CardLine(sources.restaurant, "brand")] if sources.restaurant else []
            for short, address in sources.branches:
                built += [CardLine(short, "label"), CardLine(address, "body")]
            if sources.hotline:
                built.append(CardLine(f"Hotline: {sources.hotline}", "accent"))
            lines = tuple(built)
            # long enough to read: at least 300 ms a word and 3 s, whatever length was asked
            seconds = max(seconds, reading_seconds(lines))
        elif info.id is AnimatedTemplate.INTRO_CARD and sources.restaurant:
            name = CardLine(sources.restaurant, "title")
            # a name that already starts with "Nhà hàng" needs no second "Nhà hàng" above it
            said = sources.restaurant.casefold().startswith("nhà hàng")
            lines = (name,) if said else (CardLine("Nhà hàng", "small"), name)
        return AnimatedPlan(info.id, seconds, lines)
    facts = _find_dish(sources, dish)
    reason = _dish_reason(info.id, facts)
    if reason is not None:
        raise AnimatedUnavailableError(reason)
    if info.id is AnimatedTemplate.DISH_CAROUSEL:
        return AnimatedPlan(info.id, seconds, images=facts.images, dish=facts.name)
    built = [CardLine(sources.restaurant, "brand")] if sources.restaurant else []
    built.append(CardLine(facts.name, "title"))
    if info.id is AnimatedTemplate.PRICE_CARD:
        built += [CardLine(text, "sub") for text in facts.price_lines]
        if facts.vat_note:
            built.append(CardLine(facts.vat_note, "small"))
    elif facts.category:
        built.append(CardLine(facts.category, "small"))
    return AnimatedPlan(info.id, seconds, tuple(built), dish=facts.name)


def caption_of(plan: AnimatedPlan) -> str:
    """The clip's caption: the label first, so it reads as made by the studio anywhere it shows."""
    label = origin_label(SourceOrigin.ANIMATED.value)
    what = template_info(plan.template.value).label
    return f"{label}: {what}" + (f" - {plan.dish}" if plan.dish else "")


# ---------------------------------------------------------------------------------- the job


def _full_frame(ctx: JobContext, image: ImageRef) -> Path | None:
    """The scene's sharpest frame at full size, cut from its source clip (`scene_frames`) and kept
    in `cache/animated/frames`. None when the scene or its clip is gone or ffmpeg cannot read it:
    the caller falls back to the keyframe."""
    try:
        scene_id = uuid.UUID(image.scene_id)
    except ValueError:
        return None
    with ctx.session_factory() as session:
        scene = session.get(Scene, scene_id)
        source = session.get(SourceVideo, scene.source_video_id) if scene is not None else None
        if scene is None or source is None or not source.file_path:
            return None
        start_ms, end_ms, relative = scene.start_ms, scene.end_ms, str(source.file_path)
    try:
        cache = resolve_under_data_root(FRAME_CACHE, settings=ctx.settings)
        cached = scene_frames.cached_best(cache, scene_id)
        if cached is not None:
            return cached
        video = resolve_under_data_root(relative, settings=ctx.settings)
        return scene_frames.best_frame(
            resolve_tools(ctx.settings), video, scene_id, start_ms, end_ms, cache
        )
    except (VianError, OSError) as exc:  # a missing file, a refused path, ffmpeg that failed
        logger.warning("scene %s: no full-size frame (%s: %s)", scene_id, type(exc).__name__, exc)
        return None


def picture_of(ctx: JobContext, image: ImageRef) -> Path:
    """The picture a carousel card is made from: the full-size frame of the source clip, else the
    scene's small keyframe (so a clip that was moved still gives a card, only less sharp)."""
    from vian_studio.api.media import resolve_asset

    frame = _full_frame(ctx, image)
    if frame is not None:
        return frame
    media = resolve_asset(
        ctx.session_factory, ctx.settings, f"keyframe-{image.scene_id}-{image.keyframe}"
    )
    if media is None:
        raise JobError("Một ảnh món không còn trong kho nên chưa dựng được cảnh hoạt hoạ.")
    return media.path


def _clean_pictures(ctx: JobContext, plan: AnimatedPlan) -> tuple[AnimatedPlan, list[Path]]:
    """The carousel's pictures: from the plan's candidates, the best first, the first four whose
    cut frame has no text (OCR on those few frames only) and whose scene the owner has not taken
    out since the plan was made. Fewer than two: nothing is drawn ("Thiếu ở nguồn"). Best last."""
    with ctx.session_factory() as session:
        excluded = load_exclusions(session).get("dish_carousel", frozenset())
    ocr = frame_ocr(ctx.settings)
    kept: list[tuple[ImageRef, Path]] = []
    for image in reversed(plan.images):  # the plan lists the best LAST
        if image.scene_id in excluded:
            continue
        try:
            path = picture_of(ctx, image)
        except JobError as exc:  # a scene whose clip and keyframe are both gone: the next one
            logger.warning("scene %s skipped: %s", image.scene_id, exc)
            continue
        if ocr is not None:
            try:
                spans = ocr.read(path)
            except (OSError, RuntimeError, ValueError) as exc:  # one unreadable frame: skip it
                logger.warning(
                    "scene %s: the frame could not be read for text (%s)", image.scene_id, exc
                )
                continue
            if frame_has_text(spans):
                logger.info("scene %s: text in the frame, next scene", image.scene_id)
                continue
        kept.append((image, path))
        if len(kept) == CAROUSEL_PICTURES:
            break
    if len(kept) < MIN_CLEAN:
        raise JobError(
            f"Ảnh món {plan.dish or ''} chưa đủ 2 cảnh không dính chữ ({len(kept)}): "
            f"{NOT_IN_SOURCE}.".replace("  ", " ")
        )
    kept.reverse()  # the best last again: it is the card that fills the screen
    return replace(plan, images=tuple(image for image, _ in kept)), [path for _, path in kept]


def make_animated_clip(ctx: JobContext, spec: Mapping[str, Any]) -> Path:
    """Draw the plan `spec` (a job payload) to a new mp4 in the upload inbox and return it. The
    import step stores it and removes this copy. Any failure is a `JobError` (the browser or the
    tools missing, the pictures gone): nothing is left in the inbox."""
    from vian_studio.rendering.threejs import ThreeJsError, ThreeJsStage
    from vian_studio.rendering.threejs.animated import render_animated

    plan = AnimatedPlan.from_json(spec)
    files: list[Path] = []
    if plan.template is AnimatedTemplate.DISH_CAROUSEL:
        plan, files = _clean_pictures(ctx, plan)
    out = resolve_under_data_root(
        f"{INBOX_VIDEO}/animated-{uuid.uuid4().hex}.mp4", settings=ctx.settings
    )
    try:
        render_animated(ThreeJsStage(ctx.settings), plan, out, images=files)
    except ThreeJsError as exc:
        out.unlink(missing_ok=True)
        raise JobError(str(exc)) from exc
    return out


def animated_enabled(settings: Settings) -> bool:
    return settings.render_threejs
