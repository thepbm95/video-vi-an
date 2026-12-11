"""The animated scenes (rendering/threejs/animated.py): the plan a template draws and how the
Three.js stage is asked to draw it. A fake runner stands in for Node and ffmpeg (no browser)."""

import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageStat
from tests.unit.rendering.test_threejs_stage import NODE, FakeRunner, make_stage
from tests.unit.rendering.test_threejs_stage import tools_dir as _tools_dir

from vian_studio.planning.display_text import find_banned_words, technical_codes
from vian_studio.rendering.threejs import APPROVED_EFFECTS, InvalidStageJobError
from vian_studio.rendering.threejs.animated import (
    SECONDS,
    TEMPLATES,
    AnimatedPlan,
    AnimatedPlanError,
    AnimatedTemplate,
    CardLine,
    ImageRef,
    render_animated,
    template_info,
)
from vian_studio.rendering.threejs.effects import STANDALONE_EFFECTS, effect_spec

tools_dir = _tools_dir  # the stage tests' fixture, used here by name
TITLE = (CardLine("Vị An", "brand"), CardLine("Chả cá lăng", "title"))


def card_plan(seconds: int = 3, **over: Any) -> AnimatedPlan:
    return AnimatedPlan(AnimatedTemplate.DISH_TITLE, seconds, TITLE, dish="Chả cá lăng", **over)


def picture(
    path: Path, size: tuple[int, int] = (640, 360), colour: tuple[int, int, int] = (200, 120, 40)
) -> Path:
    Image.new("RGB", size, colour).save(path, "PNG")
    return path


# ---- the six templates ---------------------------------------------------------------------


def test_there_are_six_templates_with_vietnamese_words_that_pass_the_filter() -> None:
    assert [t.id.value for t in TEMPLATES] == [
        "dish_title", "logo3d", "dish_carousel", "price_card", "place_card", "intro_card",
    ]  # fmt: skip
    assert SECONDS == (2, 3, 5)
    for info in TEMPLATES:
        for text in (info.label, info.note):
            assert text and not find_banned_words(text) and not technical_codes(text)
        assert template_info(info.id.value) is info
    with pytest.raises(AnimatedPlanError):
        template_info("spin_the_dish")


def test_the_card_page_is_standalone_never_an_overlay_or_transition() -> None:
    assert "card" in STANDALONE_EFFECTS and "card" not in APPROVED_EFFECTS
    assert effect_spec("card").mode == "opaque"
    with pytest.raises(InvalidStageJobError):
        effect_spec("card/../x")


# ---- the plan ------------------------------------------------------------------------------


def test_a_plan_keeps_its_length_range_and_clean_lines() -> None:
    for seconds in (0, 1, 13):
        with pytest.raises(AnimatedPlanError, match="2 đến 12"):
            card_plan(seconds)
    card_plan(6)  # a card is lengthened to be read (reading_seconds): up to 12 s
    with pytest.raises(AnimatedPlanError, match="không được phép"):
        AnimatedPlan(AnimatedTemplate.DISH_TITLE, 3, (CardLine("Timeline món ngon", "title"),))
    with pytest.raises(AnimatedPlanError, match="chưa có nội dung"):
        AnimatedPlan(AnimatedTemplate.PRICE_CARD, 3, ())
    with pytest.raises(AnimatedPlanError):
        AnimatedPlan(AnimatedTemplate.DISH_TITLE, 3, (CardLine("  ", "title"),))
    with pytest.raises(AnimatedPlanError):
        AnimatedPlan(AnimatedTemplate.DISH_TITLE, 3, (CardLine("x" * 91, "title"),))
    with pytest.raises(AnimatedPlanError, match="quá nhiều"):
        AnimatedPlan(
            AnimatedTemplate.DISH_TITLE, 3, tuple(CardLine("a", "small") for _ in range(8))
        )
    AnimatedPlan(AnimatedTemplate.LOGO, 2)  # the logo needs no lines


def test_the_carousel_needs_two_pictures_the_logo_and_cards_need_none() -> None:
    with pytest.raises(AnimatedPlanError, match="ít nhất hai ảnh"):
        AnimatedPlan(AnimatedTemplate.DISH_CAROUSEL, 3, images=(ImageRef("s1", 1),))
    plan = AnimatedPlan(
        AnimatedTemplate.DISH_CAROUSEL, 3, images=(ImageRef("s1", 1), ImageRef("s2", 2))
    )
    assert plan.frames == 90


def test_a_plan_survives_json_and_a_bad_payload_is_refused() -> None:
    plan = AnimatedPlan(
        AnimatedTemplate.DISH_CAROUSEL,
        5,
        images=(ImageRef("a", 2), ImageRef("b", 1)),
        dish="Chả cá lăng",
    )
    assert AnimatedPlan.from_json(json.loads(json.dumps(plan.to_json()))) == plan
    assert AnimatedPlan.from_json(card_plan().to_json()) == card_plan()
    assert "lines" not in AnimatedPlan(AnimatedTemplate.LOGO, 2).to_json()  # empty fields dropped
    for bad in (
        {},
        {"template": "nope", "seconds": 3},
        {"template": "logo3d", "seconds": "x"},
        {"template": "dish_title", "seconds": 3, "lines": [{"text": "a", "role": "huge"}]},
        {"template": "dish_title", "seconds": 3, "lines": [{"role": "title"}]},
        {"template": "dish_carousel", "seconds": 3, "images": [{"scene_id": "a"}]},
        {"template": "dish_title", "seconds": 3, "lines": [{"text": "Job", "role": "title"}]},
    ):
        with pytest.raises(AnimatedPlanError):
            AnimatedPlan.from_json(bad)


# ---- drawing --------------------------------------------------------------------------------


def test_a_text_card_is_drawn_by_the_card_page_at_the_length_asked(
    tools_dir: Path,
    tmp_path: Path,
) -> None:
    runner = FakeRunner()
    stage = make_stage(tools_dir, runner)
    for seconds in SECONDS:
        out = tmp_path / "out" / f"card{seconds}.mp4"
        result = render_animated(stage, card_plan(seconds), out)
        assert result.path == out and out.is_file()
        assert (result.frames, result.fps, result.width, result.height) == (
            seconds * 30, 30, 1080, 1920,
        )  # fmt: skip
    spec = runner.specs[-1]
    assert spec["effect"] == "card" and spec["frames"] == 150
    assert spec["params"]["lines"] == [
        {"text": "Vị An", "role": "brand"},
        {"text": "Chả cá lăng", "role": "title"},
    ]
    assert spec["params"]["font"] == "/assets/fonts/BeVietnamPro-ExtraBold.ttf"
    assert spec["params"]["frames"] == 150
    assert spec["format"] == "jpeg"
    assert [p.name for p in (tmp_path / "out").iterdir() if p.name.startswith(".")] == []


class WatchingRunner(FakeRunner):
    """A fake runner that looks at the work folder while the page would be running."""

    def __init__(self) -> None:
        super().__init__()
        self.work: list[dict[str, Any]] = []

    def __call__(self, args: Any, **kwargs: Any) -> bytes:
        if args and args[0] == NODE:
            spec = json.loads(Path(args[2]).read_text("utf-8"))
            work = Path(spec["workDir"])
            self.work.append(
                {
                    "files": sorted(
                        str(p.relative_to(work)).replace("\\", "/")
                        for p in work.rglob("*")
                        if p.is_file()
                    ),
                    "sizes": {
                        str(p.relative_to(work)).replace("\\", "/"): Image.open(p).size
                        for p in work.rglob("*.jpg")
                    },
                    "colors": {
                        str(p.relative_to(work)).replace("\\", "/"): tuple(
                            round(m / 40) for m in ImageStat.Stat(Image.open(p)).mean
                        )
                        for p in work.rglob("*.jpg")
                    },
                    "spread": {
                        str(p.relative_to(work)).replace("\\", "/"): max(
                            ImageStat.Stat(Image.open(p).crop((400, 900, 700, 1100))).stddev
                        )
                        for p in work.rglob("*.jpg")
                    },
                }
            )
        return super().__call__(args, **kwargs)


def test_the_logo_uses_a_plain_backdrop_and_a_short_clip_compresses_the_timing(
    tools_dir: Path,
    tmp_path: Path,
) -> None:
    runner = WatchingRunner()
    stage = make_stage(tools_dir, runner)
    render_animated(stage, AnimatedPlan(AnimatedTemplate.LOGO, 2), tmp_path / "logo2.mp4")
    render_animated(stage, AnimatedPlan(AnimatedTemplate.LOGO, 5), tmp_path / "logo5.mp4")
    for seen in runner.work:  # one 1080x1920 backdrop picture, nothing else
        assert seen["files"] == ["A/f0001.jpg"] and seen["sizes"] == {"A/f0001.jpg": (1080, 1920)}
        assert seen["spread"]["A/f0001.jpg"] > 0.5  # a little grain: no rings in the dark gradient
    short, long = runner.specs
    assert short["effect"] == long["effect"] == "logo3d"
    assert short["params"]["aDir"] == "/work/A" and short["params"]["aCount"] == 1
    assert (short["frames"], long["frames"]) == (60, 150)
    assert short["params"]["tIn1"] < 34 and short["params"]["sweep1"] <= 60  # inside 2 s
    assert long["params"]["tIn1"] == 34 and long["params"]["sweep1"] == 66  # not compressed
    for spec in (short, long):  # the logo of J2: 560 px, out of the upper third, no top shade
        params = spec["params"]
        assert params["width"] == 560 and params["shade"] == 0 and 0 <= params["y"] < 360
        assert params["tIn0"] <= 0  # already turning in at frame 0: no empty half second
        assert params["fadeLen"] == 9  # 0.3 s
        assert params["fadeFrom"] + params["fadeLen"] == spec["frames"]  # fades over the last 0.3 s


def test_the_carousel_flies_past_four_cards_made_from_the_pictures(
    tools_dir: Path,
    tmp_path: Path,
) -> None:
    runner = WatchingRunner()
    stage = make_stage(tools_dir, runner)
    plan = AnimatedPlan(
        AnimatedTemplate.DISH_CAROUSEL, 3, images=(ImageRef("a", 1), ImageRef("b", 1))
    )
    files = [
        picture(tmp_path / "a.png", colour=(200, 40, 40)),
        picture(tmp_path / "b.png", (300, 900), colour=(40, 40, 200)),
    ]
    render_animated(stage, plan, tmp_path / "flight.mp4", images=files)
    [seen] = runner.work
    assert seen["files"] == [f"cards/card{n}.jpg" for n in (1, 2, 3, 4)]  # two pictures, repeated
    assert set(seen["sizes"].values()) == {(1080, 1920)}  # every card is a 9:16 picture
    colors = seen["colors"]  # a is red, b is blue: the cards run back from the last picture (b)
    assert colors["cards/card4.jpg"] == colors["cards/card2.jpg"] == colors["cards/card4.jpg"]
    assert colors["cards/card4.jpg"][2] > colors["cards/card4.jpg"][0]  # the last card is b, blue
    assert colors["cards/card3.jpg"][0] > colors["cards/card3.jpg"][2]  # the one before is a
    spec = runner.specs[0]
    assert spec["effect"] == "carousel" and spec["params"]["dir"] == "/work/cards"
    assert spec["frames"] == 90 and spec["params"]["frames"] == 90


def test_the_carousel_without_its_pictures_draws_nothing(
    tools_dir: Path,
    tmp_path: Path,
) -> None:
    runner = FakeRunner()
    stage = make_stage(tools_dir, runner)
    plan = AnimatedPlan(
        AnimatedTemplate.DISH_CAROUSEL, 3, images=(ImageRef("a", 1), ImageRef("b", 1))
    )
    with pytest.raises(AnimatedPlanError, match="Thiếu ảnh"):
        render_animated(stage, plan, tmp_path / "x.mp4", images=[picture(tmp_path / "a.png")])
    assert runner.calls == [] and not (tmp_path / "x.mp4").exists()


def test_a_failed_drawing_leaves_nothing_behind(tools_dir: Path, tmp_path: Path) -> None:
    from vian_studio.media.ffmpeg import MediaCommandError
    from vian_studio.rendering.threejs import StageRenderError

    runner = FakeRunner(node_error=MediaCommandError("node", 1, "page crashed"))
    stage = make_stage(tools_dir, runner)
    out_dir = tmp_path / "inbox"
    with pytest.raises(StageRenderError):
        render_animated(stage, card_plan(), out_dir / "card.mp4")
    assert list(out_dir.iterdir()) == []  # no clip, no temp folder


# ---- how long a text card stays -----------------------------------------------------------


def test_a_text_card_lasts_300_ms_a_word_plus_the_time_to_come_and_go_and_at_least_3_s() -> None:
    from vian_studio.rendering.threejs.animated import reading_seconds

    assert reading_seconds([CardLine("Chả cá lăng", "title")]) == 3  # never under 3 s
    twenty = [CardLine(" ".join(["từ"] * 10), "body"), CardLine(" ".join(["từ"] * 10), "body")]
    assert reading_seconds(twenty) == 7  # 20 words: 6 s + 0.8 s
    assert reading_seconds([CardLine(" ".join(["từ"] * 80), "body")]) == 12  # capped


def test_the_address_card_is_narrow_and_other_cards_keep_the_page_width(
    tools_dir: Path, tmp_path: Path
) -> None:
    runner = FakeRunner()
    stage = make_stage(tools_dir, runner)
    place = AnimatedPlan(
        AnimatedTemplate.PLACE_CARD,
        6,
        (CardLine("Cơ sở 1", "label"), CardLine("12 Ngõ Huyện, Hà Nội", "body")),
    )
    render_animated(stage, place, tmp_path / "place.mp4")
    render_animated(stage, card_plan(), tmp_path / "title.mp4")
    narrow, wide = runner.specs
    assert narrow["params"]["maxWidth"] == 740 and narrow["frames"] == 180
    assert "maxWidth" not in wide["params"]
    assert [line["role"] for line in narrow["params"]["lines"]] == ["label", "body"]
