"""Thông báo tiếng Việt của route planning/timelines_edit: không chứa từ cấm, không dùng chữ 'hook'.

Quét AST các file có thông báo/nhãn gửi người dùng (bỏ docstring; prompt cho Claude thì không quét).
Từ cấm chép từ apps/web/src/lib/labels.ts (BANNED_WORDS); sửa một bên thì sửa cả bên kia.
"""

import ast
import re
from pathlib import Path

import pytest

import vian_studio

SRC = Path(vian_studio.__file__).resolve().parent

# File trả thông báo tới người dùng qua route planning/timelines_edit (kèm nhãn diff, lỗi duyệt).
USER_MESSAGE_FILES = [
    SRC / "api" / "routes" / "planning.py",
    SRC / "api" / "routes" / "timelines_edit.py",
    SRC / "planning" / "timeline_edit.py",
    SRC / "planning" / "overlay_edit.py",
    SRC / "planning" / "timeline_diff.py",
    SRC / "reviews" / "service.py",
]

# Chép từ labels.ts BANNED_WORDS (cờ i khi TS có /i; "QC" phân biệt hoa thường như TS).
BANNED_PATTERNS = [
    r"(?i)\bconcepts?\b",
    r"(?i)\bclaims?\b",
    r"(?i)\bjobs?\b",
    r"\bQC\b",
    r"(?i)\bverdicts?\b",
    r"(?i)\bevidence\b",
    r"(?i)\bCSRF\b",
    r"(?i)\bcookies?\b",
    r"(?i)\.env\b",
    r"(?i)\.ps1\b",
    r"127\.0\.0\.1",
    r"(?i)\bproxy\b",
    r"(?i)\btunnel\b",
    r"(?i)SHA-?256",
    r"(?i)\bvectors?\b",
    r"(?i)\btimelines?\b",
    r"(?i)\bstoryboards?\b",
    r"(?i)\bsemantic\b",
    r"(?i)\bjson\b",
    r"(?i)mã (tác vụ|tiến trình)",
    r"(?i)mã băm",
    r"(?i)chỉ mục",
    r"(?i)\[[a-z][a-z0-9_]*\]",
]

# Giao diện gọi câu hook là "Chữ mở đầu": máy chủ không nói "hook" với người dùng.
FORBIDDEN_PATTERNS = [*BANNED_PATTERNS, r"(?i)\bhook\b"]

VIETNAMESE = re.compile(
    r"[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]",
    re.IGNORECASE,
)


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _vietnamese_strings(path: Path) -> list[tuple[str, int, str]]:
    """(file, line, text) for each Vietnamese string literal, f-string parts included."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    skip = _docstring_ids(tree)
    found: list[tuple[str, int, str]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in skip
            and VIETNAMESE.search(node.value)
        ):
            found.append((path.name, node.lineno, node.value))
    return found


def _messages() -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    for path in USER_MESSAGE_FILES:
        out.extend(_vietnamese_strings(path))
    return out


def _hits(text: str, patterns: list[str]) -> list[str]:
    return [p for p in patterns if re.search(p, text)]


def test_scanner_sees_user_messages_and_catches_forbidden_words() -> None:
    # Guard against a vacuous pass: the scan must read the real messages and the rules must fire.
    messages = _messages()
    assert len(messages) >= 40, f"scan found only {len(messages)} Vietnamese strings"
    assert _hits("Claim không hợp lệ", BANNED_PATTERNS)
    assert _hits("Câu hook quá dài", FORBIDDEN_PATTERNS)
    assert not _hits("Chữ mở đầu có 20 từ; tối đa 14 từ.", FORBIDDEN_PATTERNS)


@pytest.mark.parametrize(
    "file,line,text",
    _messages(),
    ids=lambda v: str(v)[:60],
)
def test_user_message_has_no_banned_word_or_hook(file: str, line: int, text: str) -> None:
    hits = _hits(text, FORBIDDEN_PATTERNS)
    assert not hits, f"{file}:{line} chứa {hits}: {text!r}"
