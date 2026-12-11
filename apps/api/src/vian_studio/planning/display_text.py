"""Words staff must never read on screen, and the filter for the text the AI writes for them.

The web keeps the same list (`apps/web/src/lib/labels.ts`: BANNED_WORDS, TECHNICAL_CODE and
`friendlyText`); `tests/unit/planning/test_display_text.py` reads that file and fails when the two
lists drift. Text the AI writes and the UI shows (what a shot shows, why a plan differs, the
editor's notes) is checked here before it is stored, so a banned word never reaches the screen.
"""

import re

# (label, regular expression, flags). A flag is "i" (ignore case); the pattern is the same text as
# the web's. JavaScript's \b only sees ASCII letters, so a pattern that uses \b is matched with
# re.ASCII here too.
BANNED_WORDS: tuple[tuple[str, str, str], ...] = (
    ("concept", r"\bconcepts?\b", "i"),
    ("claim", r"\bclaims?\b", "i"),
    ("job", r"\bjobs?\b", "i"),
    ("QC", r"\bQC\b", ""),
    ("verdict", r"\bverdicts?\b", "i"),
    ("evidence", r"\bevidence\b", "i"),
    ("CSRF", r"\bCSRF\b", "i"),
    ("cookie", r"\bcookies?\b", "i"),
    (".env", r"\.env\b", "i"),
    (".ps1", r"\.ps1\b", "i"),
    ("127.0.0.1", r"127\.0\.0\.1", ""),
    ("proxy", r"\bproxy\b", "i"),
    ("tunnel", r"\btunnel\b", "i"),
    ("SHA-256", r"SHA-?256", "i"),
    ("vector", r"\bvectors?\b", "i"),
    ("timeline", r"\btimelines?\b", "i"),
    ("storyboard", r"\bstoryboards?\b", "i"),
    ("Semantic", r"\bsemantic\b", "i"),
    ("JSON", r"\bjson\b", "i"),
    ("mã tác vụ", r"mã (tác vụ|tiến trình)", "i"),
    ("mã băm", r"mã băm", "i"),
    ("chỉ mục", r"chỉ mục", "i"),
    ("file", r"\bfiles?\b", "i"),
    ("[khoá]", r"\[[a-z][a-z0-9_]*\]", "i"),
)
# snake_case identifiers (error codes, enum values) never belong in a staff message.
TECHNICAL_CODE_PATTERN = r"\b[a-z]+(?:_[a-z]+)+\b"


def _compile(pattern: str, flags: str = "") -> re.Pattern[str]:
    options = re.IGNORECASE if "i" in flags else 0
    if "\\b" in pattern:
        options |= re.ASCII
    return re.compile(pattern, options)


_COMPILED: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, _compile(pattern, flags)) for label, pattern, flags in BANNED_WORDS
)
_TECHNICAL_CODE = _compile(TECHNICAL_CODE_PATTERN)


def find_banned_words(text: str) -> list[str]:
    """The labels of the banned words `text` contains, in list order."""
    return [label for label, pattern in _COMPILED if pattern.search(text)]


def technical_codes(text: str) -> list[str]:
    """The snake_case identifiers `text` carries, in order."""
    return _TECHNICAL_CODE.findall(text)


def has_technical_code(text: str) -> bool:
    """True when `text` carries a snake_case identifier."""
    return _TECHNICAL_CODE.search(text) is not None


def is_display_safe(text: str | None) -> bool:
    """True when staff may read `text` as it is: no banned word, no technical identifier."""
    value = text or ""
    return not find_banned_words(value) and not has_technical_code(value)


def display_text(text: str | None, fallback: str) -> str:
    """`text` when it is safe to show, else `fallback` (the server's `friendlyText`)."""
    value = (text or "").strip()
    return value if value and is_display_safe(value) else fallback
