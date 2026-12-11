"""The end card ("thẻ kết thúc"): 2.5 s after the script with the restaurant's saved details.

Pure layout, no I/O. Its text comes ONLY from `EndCardContent`, built from what the owner saved
in Cài đặt > Thông tin nhà hàng (the invitation may fall back to the script's own CTA): nothing
is invented. Lines are stacked from the top of the safe zone of the 1080x1920 frame: name, at
most two branches ("short name: address"), hotline, the map, the invitation. When the block does
not fit, `plan_end_card` drops the map first (`map_dropped`: the render warns
`end_card_map_dropped`, `PUT /api/restaurant-info` saves with a note); if it still does not fit,
the layout reports problems. The renderer (`FilterGraphBuilder._card_layout`) then tries the card
without its invitation (which may be the script's CTA; warning `end_card_invite_dropped`) and,
failing that, renders without a card with the warning `end_card_skipped`: a card never fails the
render. `PUT /api/restaurant-info` refuses saved details that cannot fit, so staff learn it when
saving.
"""

from dataclasses import dataclass, replace
from pathlib import Path

from vian_studio.brand.restaurant import RestaurantDetails, short_branch_name
from vian_studio.rendering.subtitles import REF_HEIGHT, SAFE_ZONE, TextLayout, TextLayouter

# Warm dark brown: dark behind white text, yet above technical QC's blackdetect pixel threshold
# (an all-black 2.5 s card would be reported as black frames).
CARD_BACKGROUND = "0x3B2A1F"
TEXT_COLOR = "white"
INVITE_COLOR = "0xFFD54A"
MAX_CARD_BRANCHES = 2
CARD_TOP = SAFE_ZONE.top + 40
CARD_GAP = 28
MAP_BOX = (720, 420)  # the map is scaled to fit inside this box, centred


@dataclass(frozen=True)
class EndCardContent:
    name: str
    branches: tuple[tuple[str, str], ...] = ()  # (short name, address)
    hotline: str | None = None
    invite: str | None = None
    map_path: Path | None = None  # a PNG written by brand/restaurant.normalize_map


@dataclass(frozen=True)
class CardText:
    layout: TextLayout
    color: str


@dataclass(frozen=True)
class CardImage:
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class EndCardLayout:
    texts: tuple[CardText, ...]
    image: CardImage | None
    problems: tuple[str, ...]
    map_dropped: bool = False  # a map was saved but left off for lack of room

    @property
    def fits(self) -> bool:
        return not self.problems


def card_lines(content: EndCardContent) -> list[tuple[str, str, str]]:
    """(text, style, colour) of the lines above the map, in order."""
    lines = [(content.name, "card_name", TEXT_COLOR)]
    lines += [
        (f"{short_branch_name(short)}: {address}", "card_body", TEXT_COLOR)
        for short, address in content.branches[:MAX_CARD_BRANCHES]
    ]
    if content.hotline:
        lines.append((f"Hotline: {content.hotline}", "card_body", TEXT_COLOR))
    return lines


def plan_end_card(content: EndCardContent, layouter: TextLayouter) -> EndCardLayout:
    with_map = _stack(content, layouter, with_map=content.map_path is not None)
    if with_map.fits or content.map_path is None:
        return with_map
    # no room for the map: the text first, and say so (the render warns, the settings page notes)
    return replace(_stack(content, layouter, with_map=False), map_dropped=True)


def _stack(content: EndCardContent, layouter: TextLayouter, *, with_map: bool) -> EndCardLayout:
    texts: list[CardText] = []
    problems: list[str] = []
    top = CARD_TOP
    for text, style, color in card_lines(content):
        layout = layouter.layout_at(text, style, top)
        texts.append(CardText(layout, color))
        problems += layout.problems
        top = layout.top + layout.height + CARD_GAP
    image: CardImage | None = None
    if with_map:
        image = CardImage(top, *MAP_BOX)
        top += MAP_BOX[1] + CARD_GAP
        if image.top + image.height > REF_HEIGHT - SAFE_ZONE.bottom:
            problems.append("the map leaves the safe zone")
    invite = (content.invite or "").strip()
    if invite:
        layout = layouter.layout_at(invite, "card_invite", top)
        texts.append(CardText(layout, INVITE_COLOR))
        problems += layout.problems
    return EndCardLayout(tuple(texts), image, tuple(dict.fromkeys(problems)))


def content_from_info(
    info: RestaurantDetails, map_path: Path | None, cta: str | None
) -> EndCardContent:
    """The card's content: the saved info only; the invitation falls back to the script's CTA."""
    fallback = cta.strip() if cta and cta.strip() else None
    return EndCardContent(
        name=info.display_name,
        branches=tuple(
            (short_branch_name(branch.name), branch.address)
            for branch in info.branches[:MAX_CARD_BRANCHES]
        ),
        hotline=info.hotline,
        invite=info.invite or fallback,
        map_path=map_path,
    )
