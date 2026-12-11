"""Bộ quét riêng tư bắt được email, đường dẫn máy, khoá API, số điện thoại, tên tài khoản."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "quet-rieng-tu.py"


@pytest.fixture(scope="module")
def scanner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("quet_rieng_tu", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tree(tmp_path: Path, **files: str) -> Path:
    for name, text in files.items():
        target = tmp_path / name.replace("__", "/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def _kinds(scanner: ModuleType, root: Path, names: list[str] | None = None) -> list[str]:
    hits, _kept, _names = scanner.scan(root, names or [])
    return sorted({hit["loai"].split(" (")[0] for hit in hits})


def test_a_clean_tree_passes(scanner: ModuleType, tmp_path: Path) -> None:
    root = _tree(tmp_path, **{"a.md": "Xin chào, hotline để trống, đường dẫn <thư mục>\\clip"})
    assert scanner.scan(root, [])[0] == []


def test_each_kind_of_private_data_is_caught(scanner: ModuleType, tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        **{
            "mail.txt": "lien he: nguoi.that@gmail.com",
            "path.txt": "C:\\Users\\banmay\\Downloads va /Users/banmay/x va /home/banmay/y",
            "key.txt": "sk-ant-api03-abcdefghijklmnopqrstuvwx va AIzaSyA1234567890abcdefghijklmnopqrstuv",  # noqa: E501
            "tok.txt": "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8",
            "phone.txt": "goi 0912 777 888 hoac +84 912777889 hoac 0399123456",
        },
    )
    kinds = _kinds(scanner, root)
    assert {"email", "duong dan may", "so dien thoai"} <= set(kinds)
    assert any(kind.startswith("khoa/bi mat") for kind in kinds)


def test_hashes_ids_and_placeholders_are_not_false_alarms(
    scanner: ModuleType, tmp_path: Path
) -> None:
    root = _tree(
        tmp_path,
        **{
            "ids.txt": "1700000000000 0b2e5956cd18aa9253b83413e4fc4d4bf312a2f0667c8110b935ce865c041e39 0.00836",  # noqa: E501
            "ph.txt": "C:\\Users\\<ten>\\x va %USERPROFILE% va /home/<user>/y va risk-assessment-of-the-new-thing",  # noqa: E501
        },
    )
    assert scanner.scan(root, [])[0] == []


def test_an_account_name_is_caught_in_text_and_in_file_names_but_never_printed(
    scanner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _tree(tmp_path, **{"note.md": "tac gia: tuikhonghientai", "tuikhonghientai.txt": "x"})
    hits, _kept, _names = scanner.scan(root, ["tuikhonghientai"])
    assert {hit["loai"] for hit in hits} == {"ten tai khoan", "ten tai khoan trong ten tep"}
    assert all("tuikhonghientai" not in hit["noi_dung"] for hit in hits)
    assert scanner.main(["--goc", str(root), "--them-ten", "tuikhonghientai"]) == 1
    assert "tuikhonghientai" not in capsys.readouterr().out.replace("tuikhonghientai.txt", "")


def test_allowlisted_items_are_kept_with_their_reason_and_exit_code_follows(
    scanner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    allow = {
        "phones": [{"so": "0904 816 145", "tep": ["vi-an/*"], "ly_do": "hotline cong khai"}],
        "emails": [],
        "paths": [],
        "waive": [],
    }
    root = _tree(
        tmp_path,
        **{
            "scripts__quet-rieng-tu.allow.json": json.dumps(allow),
            "vi-an__r.json": '{"hotline": "0904 816 145"}',
        },
    )
    assert scanner.main(["--goc", str(root)]) == 0
    out = capsys.readouterr().out
    assert "hotline cong khai" in out and "KET QUA: SACH" in out
    _tree(tmp_path, **{"khac__r.json": '{"hotline": "0904 816 145"}'})  # outside the allowed path
    assert scanner.main(["--goc", str(root)]) == 1


def test_known_names_from_an_outside_file_match_ignoring_case_and_accents(
    scanner: ModuleType, tmp_path: Path
) -> None:
    names = tmp_path.parent / (tmp_path.name + "-ten.txt")
    names.write_text("# ghi chu\nvan mau\nvanmau\n=mùa\n", encoding="utf-8")
    root = _tree(
        tmp_path,
        **{
            "a.json": '{"t": "ANH VĂN MẪU CÓ QUA", "u": "vanmau", "v": "Van Mau"}',
            "b.txt": "MÙA HÈ ĐẾN",
        },
    )
    hits, _kept, _names = scanner.scan(root, [], names)
    lines = sorted((hit["tep"], hit["dong"]) for hit in hits)
    assert lines == [("a.json", 1), ("b.txt", 1)]
    # the name is never echoed back (folded hits say "(da che)", exact ones are masked)
    assert all("mau" not in hit["noi_dung"].lower() for hit in hits)
    assert all("mùa" not in hit["noi_dung"].lower() for hit in hits)


def test_an_accent_sensitive_name_does_not_fire_on_the_ordinary_word(
    scanner: ModuleType, tmp_path: Path
) -> None:
    names = tmp_path.parent / (tmp_path.name + "-ten.txt")
    names.write_text("=mùa\n", encoding="utf-8")
    root = _tree(tmp_path, **{"a.txt": "Tôi đi mua rau, mùa hè nóng"})
    assert [hit["tep"] for hit in scanner.scan(root, [], names)[0]] == ["a.txt"]
    root2 = _tree(tmp_path / "x", **{"a.txt": "Tôi đi mua rau ở chợ"})
    assert scanner.scan(root2, [], names)[0] == []


def test_a_platform_clip_id_in_a_file_name_is_caught(scanner: ModuleType, tmp_path: Path) -> None:
    clip = "1700000000001_" + "9" * 19 + "_" + "9" * 19 + ".mp4"
    root = _tree(
        tmp_path, **{"idx.json": '{"clip": "' + clip + '"}', "ok.json": '{"clip": "clip-096.mp4"}'}
    )
    hits, _kept, _names = scanner.scan(root, [])
    assert [(hit["tep"], hit["loai"]) for hit in hits] == [
        ("idx.json", "ID nen tang trong ten clip")
    ]
