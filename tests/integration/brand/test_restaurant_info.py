"""Thông tin nhà hàng is one `settings` row (no migration); the map is re-encoded as a bounded
PNG; the end card content is built from it and nothing else."""

from pathlib import Path

import pytest
from PIL import Image
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.restaurant import (
    RESTAURANT_INFO_KEY,
    Branch,
    InvalidImageError,
    RestaurantInfo,
    load_restaurant_info,
    looks_like_image,
    map_file,
    normalize_map,
    save_restaurant_info,
)
from vian_studio.config import Settings
from vian_studio.models import Setting
from vian_studio.rendering.end_card import content_from_info

INFO = RestaurantInfo(
    display_name="Nhà hàng Vị An",
    branches=[
        Branch(name="Cơ sở 1", address="12 Phố Huế"),
        Branch(name="Cơ sở 2", address="45 Láng Hạ"),
        Branch(name="Cơ sở 3", address="9 Trần Duy Hưng"),
    ],
    hotline="0912 345 678",
)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def test_nothing_saved_reads_as_none_and_a_saved_row_round_trips(
    factory: sessionmaker[Session],
) -> None:
    with factory() as session:
        assert load_restaurant_info(session) is None
        save_restaurant_info(session, INFO)
        session.commit()
    with factory() as session:
        assert load_restaurant_info(session) == INFO
        row = session.get(Setting, RESTAURANT_INFO_KEY)
        assert row is not None and row.value["display_name"] == "Nhà hàng Vị An"


def test_a_broken_row_reads_as_not_saved(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        session.add(Setting(key=RESTAURANT_INFO_KEY, value={"display_name": ""}))
        session.commit()
    with factory() as session:
        assert load_restaurant_info(session) is None


def test_blank_optional_fields_become_none() -> None:
    info = RestaurantInfo(
        display_name="Vị An",
        branches=[Branch(name="CS1", address="1 Phố Huế")],
        hotline="  ",
        invite="",
        map_upload_id="",
    )
    assert (info.hotline, info.invite, info.map_upload_id) == (None, None, None)


@pytest.mark.parametrize("hotline", ["abc", "12", "0912 345 678 999 000 111"])
def test_a_hotline_is_a_short_phone_number(hotline: str) -> None:
    with pytest.raises(ValidationError):
        RestaurantInfo(
            display_name="Vị An", branches=[Branch(name="CS1", address="1")], hotline=hotline
        )


def test_the_map_is_re_encoded_as_a_bounded_png(settings: Settings, tmp_path: Path) -> None:
    source = tmp_path / "in.jpg"
    Image.new("RGB", (3000, 1500), (10, 200, 30)).save(source, format="JPEG")
    upload_id = "0123456789abcdef0123456789abcdef"
    target = settings.data_root / "brand" / "map" / f"{upload_id}.png"
    normalize_map(source, target)
    with Image.open(target) as image:
        assert image.format == "PNG" and image.size == (960, 480)
    assert map_file(settings, upload_id) == target.resolve()
    assert map_file(settings, "../../etc/passwd") is None
    assert map_file(settings, None) is None and map_file(settings, "f" * 32) is None


def test_a_phone_jpeg_with_a_second_picture_mpo_is_a_jpeg(tmp_path: Path) -> None:
    """Many phone cameras save JPEGs with an extra picture inside; Pillow reports them as "MPO"
    (still a JPEG file: same magic bytes). The first picture is used."""
    source = tmp_path / "phone.jpg"
    first = Image.new("RGB", (800, 600), (200, 30, 30))
    first.save(source, format="MPO", save_all=True, append_images=[Image.new("RGB", (800, 600))])
    with Image.open(source) as image:
        assert image.format == "MPO"
    assert looks_like_image(source.read_bytes()[:8])
    target = tmp_path / "out.png"
    normalize_map(source, target)
    with Image.open(target) as image:
        assert image.format == "PNG" and image.size == (800, 600)
        red, green, blue = image.convert("RGB").getpixel((400, 300))  # type: ignore[misc]
        assert red > 150 and green < 80 and blue < 80


def test_something_that_is_not_an_image_is_refused(tmp_path: Path) -> None:
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"garbage" * 10)
    with pytest.raises(InvalidImageError):
        normalize_map(bad, tmp_path / "out.png")
    assert not (tmp_path / "out.png").exists()
    assert looks_like_image(b"\x89PNG\r\n\x1a\n0000") and looks_like_image(b"\xff\xd8\xff\xe0")
    assert not looks_like_image(b"GIF89a")


def test_the_card_content_comes_from_the_saved_info_only() -> None:
    content = content_from_info(INFO, None, "Bạn chọn món nào?")
    assert content.name == "Nhà hàng Vị An"
    assert content.branches == (("Cơ sở 1", "12 Phố Huế"), ("Cơ sở 2", "45 Láng Hạ"))
    assert content.hotline == "0912 345 678"
    assert content.invite == "Bạn chọn món nào?"  # no invite saved: the script's own CTA
    saved = INFO.model_copy(update={"invite": "Ghé Vị An nhé!"})
    assert content_from_info(saved, None, "Bạn chọn món nào?").invite == "Ghé Vị An nhé!"
    assert content_from_info(INFO, None, None).invite is None


def test_content_from_info_normalizes_numbered_branch_names() -> None:
    mixed = INFO.model_copy(
        update={
            "branches": [
                Branch(name="Cơ Sở 1", address="145 Hoàng Cầu"),
                Branch(name="Cơ sở 2", address="37 Quang Trung"),
            ]
        }
    )
    content = content_from_info(mixed, None, None)
    assert content.branches == (
        ("Cơ sở 1", "145 Hoàng Cầu"),
        ("Cơ sở 2", "37 Quang Trung"),
    )
