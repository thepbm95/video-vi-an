#!/usr/bin/env python3
"""Quet rieng tu: quet ca goi tim thong tin khong duoc dua len repo cong khai.

    python scripts/quet-rieng-tu.py [--goc THU_MUC] [--them-ten TEN ...] [--ten-can-che TEP_NGOAI_GOI] [--json]

Tim: email, duong dan may (C:\\Users\\..., /Users/..., /home/...), khoa API (sk-, AIza, ghp_,
xox, AKIA, khoa rieng), so dien thoai VN ca nhan (0[35789]x xxx xxxx, +84...), ten tai khoan
(tai khoan Windows/may dang chay, git config cua may, them bang --them-ten), va tac gia cua
lich su git trong goi (phai la "Vi An Studio" <noreply@example.invalid>).

Muc duoc giu co chu dich nam trong scripts/quet-rieng-tu.allow.json, moi muc kem ly do; bao cao
liet ke ro cac muc da giu. Thoat 0 khi sach, 1 khi con muc trung, 2 khi loi chay.
"""

import argparse
import fnmatch
import getpass
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

NEUTRAL_AUTHOR = ("Vi An Studio", "noreply@example.invalid")
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "__pycache__", ".next",
    ".pytest_cache", ".ruff_cache", ".mypy_cache", ".superpowers",
}
# Thu muc sinh ra luc cai/chay, khong thuoc goi (tinh tu goc goi).
SKIP_PATHS = {"data", "apps/web/out"}
# Chinh bo quet va file cho phep cua no (chua mau regex va muc duoc giu) khong quet chinh minh.
SELF_FILES = {"scripts/quet-rieng-tu.py", "scripts/quet-rieng-tu.allow.json"}
SKIP_SUFFIXES = {
    ".ttf", ".otf", ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico",
    ".mp4", ".mov", ".mp3", ".wav", ".zip", ".gz", ".db", ".sqlite", ".pdf", ".pyc",
}
MAX_BYTES = 8 * 1024 * 1024

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
WIN_PATH = re.compile(r"(?i)\b[A-Z]:[\\/]+(?:Users|Documents and Settings)[\\/]+([^\\/\s\"'<>|:*?]+)")
POSIX_PATH = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home)/([^/\s\"'<>|:*?]+)")
KEYS = [
    ("khoa sk-", re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}")),
    ("khoa AIza", re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{30,}")),
    ("token GitHub ghp_/gho_/ghu_/ghs_/ghr_", re.compile(r"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{30,}")),
    ("token GitHub github_pat_", re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{40,}")),
    ("token Slack xox", re.compile(r"(?<![A-Za-z0-9])xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("khoa AWS AKIA", re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Za-z0-9])")),
    ("khoa rieng PEM", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY")),
    (
        "gan bi mat truc tiep",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*[\"'][A-Za-z0-9_\-/+=]{16,}[\"']"
        ),
    ),
]
# 0 + (3|5|7|8|9) + 8 chu so, hoac +84/84 + ...; khong dinh vao chuoi so/chu dai hon (hash, id).
# Ten file tai tu nen tang (<13 so thoi gian>_<ID 15-20 so>[_<ID>]): lo nguon video/tai khoan.
PLATFORM_ID = re.compile(r"(?<![0-9])\d{13}_\d{15,20}(?:_\d{15,20})?(?![0-9])")
PHONE = re.compile(
    r"(?<![0-9A-Za-z_.])(?:\+?84|0)[ .-]?[35789](?:[ .-]?\d){8}(?![0-9A-Za-z_])"
)
PLACEHOLDER_USER = re.compile(r"^(?:<.*>|%.*%|\$.*|\{.*\}|\[.*\]|\.\.\.|\*|ten|user|username|you|your|public|default|all users|example|<ten>)$", re.I)


def load_allow(root):
    path = root / "scripts" / "quet-rieng-tu.allow.json"
    if not path.is_file():
        return {"phones": [], "emails": [], "paths": [], "waive": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: data.get(k, []) for k in ("phones", "emails", "paths", "waive")}


def machine_names(extra):
    names = set(extra)
    for value in (getpass.getuser(), os.environ.get("USERNAME", ""), os.environ.get("USER", "")):
        names.add(value)
    for key in ("user.name", "user.email"):
        try:
            out = subprocess.run(
                ["git", "config", "--global", key], capture_output=True, text=True, timeout=10
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            out = ""
        if out:
            names.add(out.split("@")[0] if key == "user.email" else out)
    return sorted(n for n in names if n and len(n) >= 3)


def fold(text):
    """Bo dau + thuong hoa: "NGUYỄN VĂN A" va "nguyen van a" thanh cung mot chuoi."""
    text = unicodedata.normalize("NFD", text.replace(chr(273), "d").replace(chr(272), "D"))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def load_known_names(path):
    """Doc danh sach ten da biet phai che tu TEP NGOAI GOI (moi dong 1 ten, # la ghi chu).
    Mac dinh so khop khong phan biet hoa thuong va bo dau; dong bat dau bang = chi khong phan
    biet hoa thuong, GIU dau (dung cho ten ngan de trung tu thuong, vd =mơ khac "mo" (mo rong))."""
    if not path:
        return [], []
    folded, exact = [], []
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("="):
            exact.append(line[1:].strip())
        else:
            folded.append(fold(line))
    return [n for n in folded if n], [n for n in exact if n]


def names_regex(names, *, fold_mode):
    parts = [r"\s+".join(re.escape(w) for w in n.split()) for n in names]
    edge = r"(?<![a-z0-9])" if fold_mode else r"(?<!\w)"
    tail = r"(?![a-z0-9])" if fold_mode else r"(?!\w)"
    return re.compile(edge + "(?:" + "|".join(parts) + ")" + tail, re.I | re.U)


def mask(name):
    return name[0] + "*" * (len(name) - 2) + name[-1] if len(name) > 2 else "***"


def iter_files(root):
    for base, dirs, files in os.walk(root):
        here = Path(base).relative_to(root).as_posix()
        dirs[:] = [
            d for d in dirs
            if d not in SKIP_DIRS and (d if here == "." else here + "/" + d) not in SKIP_PATHS
        ]
        for name in files:
            if name == ".git":
                continue
            path = Path(base) / name
            if path.suffix.lower() in SKIP_SUFFIXES:
                continue
            try:
                if path.stat().st_size > MAX_BYTES:
                    continue
            except OSError:
                continue
            yield path


def rel(root, path):
    return path.relative_to(root).as_posix()


def digits(text):
    return re.sub(r"\D", "", text)


def scan(root, extra_names, known_file=None):
    allow = load_allow(root)
    allowed_phones = {}
    for item in allow["phones"]:
        allowed_phones.setdefault(digits(item["so"]), []).append(item)
    allowed_emails = [item for item in allow["emails"]]
    allowed_paths = [item for item in allow["paths"]]
    folded_names, exact_names = load_known_names(known_file)
    names = machine_names(extra_names) + exact_names
    name_re = names_regex(names, fold_mode=False) if names else None
    fold_re = names_regex(folded_names, fold_mode=True) if folded_names else None
    names = names + folded_names
    hits = []
    kept = []

    def hit(kind, path, line, text):
        rule = waived(kind, path)
        if rule is not None:
            kept.append({"loai": kind, "tep": path, "dong": line, "gia_tri": text, "ly_do": rule["ly_do"]})
            return
        hits.append({"loai": kind, "tep": path, "dong": line, "noi_dung": text})

    def waived(kind, name):
        return next(
            (
                item for item in allow["waive"]
                if kind.startswith(item["loai"]) and fnmatch.fnmatch(name, item["tep"])
            ),
            None,
        )

    for path in iter_files(root):
        name = rel(root, path)
        if name in SELF_FILES:
            continue
        if name_re is not None and name_re.search(name):
            hit("ten tai khoan trong ten tep", name, 0, mask(name_re.search(name).group(0)))
        if fold_re is not None and fold_re.search(fold(name)):
            hit("ten can che trong ten tep", name, 0, "(da che)")
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\0" in raw[:4096]:
            continue
        text = raw.decode("utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            for match in EMAIL.finditer(line):
                address = match.group(0)
                rule = next(
                    (
                        item for item in allowed_emails
                        if item["email"].lower() == address.lower()
                        and any(fnmatch.fnmatch(name, pat) for pat in item.get("tep", ["*"]))
                    ),
                    None,
                )
                if rule is not None:
                    kept.append({"loai": "email", "tep": name, "dong": number, "gia_tri": address, "ly_do": rule["ly_do"]})
                else:
                    hit("email", name, number, address)
            for pattern in (WIN_PATH, POSIX_PATH):
                for match in pattern.finditer(line):
                    user = match.group(1)
                    if PLACEHOLDER_USER.match(user) or any(fnmatch.fnmatch(name, pat) for pat in allowed_paths):
                        continue
                    hit("duong dan may", name, number, match.group(0)[:60])
            for label, pattern in KEYS:
                if pattern.search(line):
                    hit("khoa/bi mat (" + label + ")", name, number, label)
            if PLATFORM_ID.search(line):
                hit("ID nen tang trong ten clip", name, number, "(da che)")
            for match in PHONE.finditer(line):
                found = digits(match.group(0))
                key = found if found.startswith("0") else "0" + found[2:] if found.startswith("84") else found
                rule = next(
                    (
                        item for item in allowed_phones.get(key, [])
                        if any(fnmatch.fnmatch(name, pat) for pat in item.get("tep", ["*"]))
                    ),
                    None,
                )
                if rule is not None:
                    kept.append({"loai": "so dien thoai", "tep": name, "dong": number, "gia_tri": match.group(0), "ly_do": rule["ly_do"]})
                else:
                    hit("so dien thoai", name, number, match.group(0))
            if name_re is not None:
                found = name_re.search(line)
                if found:
                    hit("ten tai khoan", name, number, mask(found.group(0)))
            if fold_re is not None and fold_re.search(fold(line)):
                hit("ten can che (khong phan biet hoa thuong/dau)", name, number, "(da che)")
    hits.extend(git_authors(root))
    return hits, kept, names


def git_authors(root):
    if not (root / ".git").exists():
        return []
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "--all", "--format=%an|%ae|%cn|%ce"],
            capture_output=True, text=True, timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    bad = []
    for line in sorted(set(out.splitlines())):
        parts = line.split("|")
        if len(parts) == 4 and not all(
            (parts[i], parts[i + 1]) == NEUTRAL_AUTHOR for i in (0, 2)
        ):
            bad.append({"loai": "tac gia git khong trung tinh", "tep": ".git", "dong": 0, "noi_dung": "co commit khong phai Vi An Studio"})
    config = root / ".git" / "config"
    if config.is_file():
        text = config.read_text(encoding="utf-8", errors="replace")
        for match in re.finditer(r"(?m)^\s*(url|email|name)\s*=\s*(.+?)\s*$", text):
            key, val = match.group(1), match.group(2)
            if (key == "name" and val == NEUTRAL_AUTHOR[0]) or (key == "email" and val == NEUTRAL_AUTHOR[1]):
                continue
            bad.append({"loai": "cau hinh git", "tep": ".git/config", "dong": 0, "noi_dung": "co url/email/name trong .git/config"})
            break
    return bad


def main(argv=None):
    parser = argparse.ArgumentParser(description="Quet rieng tu toan goi")
    parser.add_argument("--goc", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--them-ten", nargs="*", default=[], help="ten tai khoan can chan (khong in ra)")
    parser.add_argument(
        "--ten-can-che",
        type=Path,
        default=os.environ.get("VIAN_QUET_TEN_CAN_CHE") or None,
        help="tep NGOAI goi: moi dong 1 ten da biet phai che (khong commit vao goi)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    root = args.goc.resolve()
    if not root.is_dir():
        print("Khong thay thu muc goi: " + str(root), file=sys.stderr)
        return 2
    try:
        hits, kept, names = scan(root, args.them_ten, args.ten_can_che)
    except (OSError, ValueError, KeyError) as exc:
        print("Loi quet: " + repr(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"trung": hits, "giu": kept}, ensure_ascii=False, indent=1))
        return 1 if hits else 0
    files = sum(1 for _ in iter_files(root))
    print("QUET RIENG TU - goc: (thu muc goi), " + str(files) + " tep van ban")
    print("Ten tai khoan da chan: " + str(len(names)) + " (khong in ra)")
    print("Quy tac: email, duong dan may, khoa API, so dien thoai VN, ten tai khoan, tac gia git")
    print("")
    print("MUC DUOC GIU CO CHU DICH (" + str(len(kept)) + "):")
    shown = set()
    for item in kept:
        key = (item["loai"], item["gia_tri"], item["tep"])
        if key in shown:
            continue
        shown.add(key)
        print("  - " + item["loai"] + " " + item["gia_tri"] + " trong " + item["tep"] + " (dong " + str(item["dong"]) + "): " + item["ly_do"])
    print("")
    print("CON TRUNG (" + str(len(hits)) + "):")
    for item in hits[:200]:
        print("  - [" + item["loai"] + "] " + item["tep"] + ":" + str(item["dong"]) + "  " + item["noi_dung"])
    print("")
    print("KET QUA: " + ("SACH" if not hits else "KHONG DAT - con " + str(len(hits)) + " muc"))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
