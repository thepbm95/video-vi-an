"""Looks 12 (blur to sharp), 18 (note and arrow) and 26 (scramble), the cheap way (T11g): no baked
picture sequence. 12 is one picture whose blur steps down in gblur windows, 26 is at most 11 small
pictures that come and go, 18 is a note picture whose arrow is a drawn-on annotation."""

import io
from typing import Any

import numpy as np
from PIL import Image
from tests.unit.rendering.test_look_motion_render import (
    BOUNDS,
    FONT,
    SOURCE,
    build,
    chains,
    plain,
    styled,
    warned,
)

from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.look_motion import BLUR_SIGMAS, OWN_MOTION, beats
from vian_studio.rendering.text_looks import (
    DRAWN_LOOKS,
    EXPENSIVE_LOOKS,
    LookRequest,
    look_png,
)
from vian_studio.rendering.text_looks_more import SCRAMBLE_FRAMES, look_pieces

LINES = ("Ngon khó", "cưỡng!")


def image(png: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))


def test_the_three_looks_are_drawn_and_cost_nothing_of_the_cap() -> None:
    assert {"12", "18", "26"} <= set(DRAWN_LOOKS)
    assert not {"12", "18", "26"} & EXPENSIVE_LOOKS
    assert (OWN_MOTION["12"], OWN_MOTION["18"], OWN_MOTION["26"]) == ("blur", "pop", "pieces")
    for look in ("12", "18", "26"):
        png = look_png(LookRequest(look, LINES))
        assert png.width > 100 and png.height > 50
        assert look_png(LookRequest(look, LINES)) is look_png(LookRequest(look, LINES))
        assert image(png.png)[..., 3].any()


def test_the_scramble_is_at_most_twelve_small_pictures_the_last_one_resting() -> None:
    request = LookRequest("26", LINES)
    pieces = look_pieces(request)
    assert len(pieces) == SCRAMBLE_FRAMES + 1 <= 12
    assert [p.kind for p in pieces] == ["frame"] * SCRAMBLE_FRAMES + ["rest"]
    rest = look_png(request)
    assert all((p.width, p.height) == (rest.width, rest.height) for p in pieces)
    assert all((p.x, p.y) == (0, 0) for p in pieces)
    assert image(pieces[-1].png).tolist() == image(rest.png).tolist()  # the end is the picture
    frames = [image(p.png) for p in pieces[:-1]]
    assert not np.array_equal(frames[0], image(rest.png))  # it starts scrambled
    assert not np.array_equal(frames[0], frames[1])
    last = (frames[-1] != image(rest.png)).any(axis=2).sum()
    first = (frames[0] != image(rest.png)).any(axis=2).sum()
    assert last < first  # and settles letter by letter
    assert look_pieces(request) == look_pieces(request)  # the same request, the same frames


def test_a_scramble_frame_only_comes_for_its_step_and_the_resting_one_stays() -> None:
    pieces = look_pieces(LookRequest("26", LINES))
    timing = beats("26", pieces, 3000)
    assert [b.at_ms for b in timing] == sorted(b.at_ms for b in timing)
    assert all(b.hold_ms for b in timing[:-1]) and timing[-1].hold_ms is None
    short = beats("26", pieces, 600)
    assert max(b.at_ms for b in short) <= 0.75 * 600 + 1  # it shrinks with a short text


def test_look_12_blurs_in_steps_and_look_26_runs_no_geq() -> None:
    plan = build(styled(plain(), o0={"look": "12", "text": "Nóng hổi vừa thổi"}))
    blurs = [c for c in plan.filter_graph.split(";") if "gblur=" in c]
    assert len(blurs) == len(BLUR_SIGMAS)
    sigmas = [float(c.split("gblur=sigma=")[1].split(":")[0]) for c in blurs]
    assert sigmas == sorted(sigmas, reverse=True) and sigmas[-1] < 2  # sharper every window
    assert "geq=" not in plan.filter_graph and not warned(plan, "look_cost_capped")
    assert [c for c in chains(plan, "setpts=PTS+") if "gblur" in c][0].count(
        "trim=start=0.000"
    ) == 1
    scramble = build(styled(plain(), o0={"look": "26", "text": "Ngon khó cưỡng"}))
    assert "geq=" not in scramble.filter_graph
    inputs = [a for a in scramble.argv if a.startswith("look_")]
    assert len(inputs) == SCRAMBLE_FRAMES + 1
    assert not warned(scramble, "text_look_skipped") and not warned(scramble, "look_cost")


def test_look_12_and_26_are_never_capped_with_a_costly_look_present() -> None:
    draft = styled(
        plain(), o0={"look": "11", "text": "Nóng hổi vừa thổi"}, o1={"look": "26", "text": "Ngon"}
    )
    plan = build(draft)
    assert not warned(plan, "look_cost_capped")


def with_dish(point: tuple[float, float] | None) -> Any:
    dish = {} if point is None else {s: point for s in BOUNDS}
    return RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT, dish_focus=dish
    )


def test_a_note_draws_an_arrow_to_the_dish_after_it_has_popped() -> None:
    draft = styled(plain(), o0={"look": "18", "text": "Nhìn là thèm!", "position": "top"})
    plan = build(draft, with_dish((0.5, 0.55)))
    assert any(s.name.startswith("annotation_00_100") for s in plan.staged)  # numbered apart
    geq = [c for c in plan.filter_graph.split(";") if "geq=" in c]
    assert len(geq) == 1 and "trim=start=0.150" in geq[0]
    start = f"{(0 + 500 + 150) / 1000:.3f}"  # the text starts at 0 ms: 500 ms for the pop
    assert f"setpts=PTS+{start}/TB" in geq[0]
    assert not warned(plan, "annotation_skipped")
    free = build(draft, with_dish(None))  # no dish known: straight down from the note
    assert any(s.name.startswith("annotation_00_100") for s in free.staged)
    first = next(s for s in plan.staged if s.name.startswith("annotation_00_100"))
    other = next(s for s in free.staged if s.name.startswith("annotation_00_100"))
    assert first.data != other.data


def test_a_note_whose_dish_is_under_the_note_keeps_its_text_and_warns() -> None:
    draft = styled(plain(), o0={"look": "18", "text": "Nhìn là thèm!", "position": "top"})
    plan = build(draft, with_dish((0.5, 0.15)))  # the dish is where the note is
    assert warned(plan, "annotation_skipped")
    assert any(s.name.startswith("look_") for s in plan.staged)
