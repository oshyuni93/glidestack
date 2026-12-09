#!/usr/bin/env python3
"""
KRDS & KWCAG 2.2 / Air-gapped Static Auditor for GlideStack Frontend.
Usage: python3 check_krds.py [frontend_dir]
"""
import os
import re
import sys
from pathlib import Path

EXTERNAL_CDN_PATTERNS = [
    r"https?://cdn\.jsdelivr\.net",
    r"https?://unpkg\.com",
    r"https?://fonts\.googleapis\.com",
    r"https?://fonts\.gstatic\.com",
    r"https?://cdnjs\.cloudflare\.com",
]


def scan_file(path: Path):
    errors = []
    warnings = []
    text = path.read_text(encoding="utf-8", errors="ignore")
    rel = str(path)

    # 1. External CDN check (Air-gapped hard error)
    for pat in EXTERNAL_CDN_PATTERNS:
        for m in re.finditer(pat, text, re.IGNORECASE):
            line_no = text.count("\n", 0, m.start()) + 1
            errors.append(f"{rel}:{line_no} [AIRGAP_CDN] External CDN reference forbidden: {m.group(0)}")

    # 2. Outline removal check (KWCAG 2.2 focus visibility error)
    if path.suffix in (".css", ".scss", ".vue"):
        for m in re.finditer(r"outline\s*:\s*(none|0)\s*;", text, re.IGNORECASE):
            line_no = text.count("\n", 0, m.start()) + 1
            ctx_end = min(len(text), m.end() + 200)
            if "box-shadow" not in text[m.start():ctx_end] and "focus-visible" not in text[max(0, m.start()-120):ctx_end]:
                errors.append(f"{rel}:{line_no} [A11Y_FOCUS] Avoid 'outline: none/0' without visible focus replacement")

    # 3. Vue / HTML accessibility & KRDS checks
    if path.suffix in (".vue", ".html"):
        template_match = re.search(r"<template>([\s\S]*?)</template>", text)
        tpl = template_match.group(1) if template_match else text
        tpl_offset = text[:template_match.start(1)].count("\n") if template_match else 0

        # 3a. Tables missing caption / aria-label
        for m in re.finditer(r"<table([^>]*)>([\s\S]*?)</table>", tpl, re.IGNORECASE):
            attrs, inner = m.group(1), m.group(2)
            line_no = tpl_offset + tpl.count("\n", 0, m.start()) + 1
            if "aria-label" not in attrs.lower() and "<caption" not in inner.lower():
                warnings.append(f"{rel}:{line_no} [A11Y_TABLE] <table> missing <caption> or aria-label")

        # 3b. <th> missing scope
        for m in re.finditer(r"<th(\s[^>]*)?>", tpl, re.IGNORECASE):
            attrs = m.group(1) or ""
            line_no = tpl_offset + tpl.count("\n", 0, m.start()) + 1
            if "scope=" not in attrs.lower():
                warnings.append(f"{rel}:{line_no} [A11Y_TH] <th> missing scope='col' or scope='row'")

        # 3c. Form controls missing id or aria-label
        for m in re.finditer(r"<(input|select|textarea)\b([^>]*)>", tpl, re.IGNORECASE):
            tag, attrs = m.group(1), m.group(2)
            line_no = tpl_offset + tpl.count("\n", 0, m.start()) + 1
            if not re.search(r"\b(id|aria-label|aria-labelledby)\s*=", attrs, re.IGNORECASE):
                warnings.append(f"{rel}:{line_no} [A11Y_FORM] <{tag}> missing id/aria-label for <label for> binding")

        # 3d. Inline hardcoded hex colors in template
        for m in re.finditer(r'style="[^"]*#[0-9a-fA-F]{3,8}[^"]*"', tpl):
            line_no = tpl_offset + tpl.count("\n", 0, m.start()) + 1
            warnings.append(f"{rel}:{line_no} [KRDS_TOKEN] Inline hardcoded hex color found; prefer --krds-* CSS token")

    return errors, warnings


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("frontend")
    if not root.exists():
        print(f"Directory not found: {root}")
        return 2

    targets = []
    idx = root / "index.html"
    if idx.exists():
        targets.append(idx)
    src_dir = root / "src"
    if src_dir.exists():
        for ext in ("*.vue", "*.css", "*.scss", "*.js", "*.ts"):
            targets.extend(sorted(src_dir.rglob(ext)))

    all_errors = []
    all_warnings = []
    for f in targets:
        errs, warns = scan_file(f)
        all_errors.extend(errs)
        all_warnings.extend(warns)

    print(f"=== KRDS & KWCAG 2.2 Audit Summary ({len(targets)} files scanned) ===")
    print(f"ERRORS  : {len(all_errors)}")
    print(f"WARNINGS: {len(all_warnings)}")
    for e in all_errors:
        print(f"  [ERROR] {e}")
    for w in all_warnings[:25]:
        print(f"  [WARN]  {w}")
    if len(all_warnings) > 25:
        print(f"  ... and {len(all_warnings) - 25} more warnings (fix progressively during KRDS migration)")

    return 1 if all_errors else 0


if __name__ == "__main__":
    sys.exit(main())
