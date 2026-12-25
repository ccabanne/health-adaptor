#!/usr/bin/env python3
"""Precompile Jinja2 HTML templates into Python modules for jinja2.ModuleLoader.

Usage:
    python scripts/compile_templates.py          # compile templates/*.html -> templates/_compiled/
    python scripts/compile_templates.py --check  # exit non-zero if compiled templates are stale
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

import jinja2

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATES_DIR = REPO_ROOT / "templates"
DEFAULT_OUTPUT_DIR = DEFAULT_TEMPLATES_DIR / "_compiled"


def compile_templates(
    templates_dir: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> List[Path]:
    src_dir = templates_dir if templates_dir is not None else DEFAULT_TEMPLATES_DIR
    dst_dir = output_dir if output_dir is not None else DEFAULT_OUTPUT_DIR

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(src_dir)),
        autoescape=True,
    )

    dst_dir.mkdir(parents=True, exist_ok=True)
    for stale in dst_dir.glob("tmpl_*.py"):
        stale.unlink()

    env.compile_templates(
        str(dst_dir),
        extensions=["html"],
        zip=None,
        ignore_errors=False,
    )
    return sorted(dst_dir.glob("tmpl_*.py"))


def check_templates_up_to_date(
    templates_dir: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> bool:
    src_dir = templates_dir if templates_dir is not None else DEFAULT_TEMPLATES_DIR
    dst_dir = output_dir if output_dir is not None else DEFAULT_OUTPUT_DIR
    if not dst_dir.is_dir():
        return False

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        expected_files = compile_templates(templates_dir=src_dir, output_dir=tmp_path)
        actual_files = sorted(dst_dir.glob("tmpl_*.py"))
        if [p.name for p in expected_files] != [p.name for p in actual_files]:
            return False
        for exp, act in zip(expected_files, actual_files):
            if exp.read_bytes() != act.read_bytes():
                return False
    return True


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Precompile Jinja2 templates for ModuleLoader.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify templates/_compiled/ matches templates/*.html without writing files.",
    )
    args = parser.parse_args(argv)

    if args.check:
        if check_templates_up_to_date():
            print("Compiled templates are up to date.")
            return 0
        print("Compiled templates are out of date. Run: python scripts/compile_templates.py", file=sys.stderr)
        return 1

    compiled = compile_templates()
    print(f"Compiled {len(compiled)} templates into {DEFAULT_OUTPUT_DIR}:")
    for path in compiled:
        print(f"  - {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
