#!/usr/bin/env python3
"""Inspect a Google Form URL and print question titles, types, and entry.<ID> keys."""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any

import httpx

TYPE_LABELS: dict[int, str] = {
    0: "Short Answer",
    1: "Paragraph",
    2: "Multiple Choice",
    3: "Dropdown",
    4: "Checkboxes",
    5: "Linear Scale",
    6: "Section Header",
    7: "Grid",
    8: "Page Break",
    9: "Date",
    10: "Time",
    11: "Image",
    12: "Video",
    13: "File Upload",
}

_LOAD_DATA_RE = re.compile(r"FB_PUBLIC_LOAD_DATA_\s*=\s*")


def parse_form_html(html: str) -> list[dict[str, Any]]:
    """Parse FB_PUBLIC_LOAD_DATA_ from Google Form HTML and return field metadata."""
    match = _LOAD_DATA_RE.search(html)
    if not match:
        raise ValueError("Could not find FB_PUBLIC_LOAD_DATA_ in the form HTML.")

    decoder = json.JSONDecoder()
    data, _end_idx = decoder.raw_decode(html, match.end())

    if not isinstance(data, list) or len(data) < 2 or not isinstance(data[1], list):
        raise ValueError("Unexpected FB_PUBLIC_LOAD_DATA_ structure.")

    questions = data[1][1] if len(data[1]) > 1 and isinstance(data[1][1], list) else []
    fields: list[dict[str, Any]] = []

    for item in questions:
        if not isinstance(item, list) or len(item) < 4:
            continue
        title = item[1] if len(item) > 1 and item[1] is not None else ""
        type_code = item[3]
        type_name = TYPE_LABELS.get(type_code, f"Unknown ({type_code})")

        raw_entries = item[4] if len(item) > 4 else None
        entry_id: int | None = None
        if isinstance(raw_entries, list) and raw_entries:
            first_entry = raw_entries[0]
            if isinstance(first_entry, list) and first_entry and isinstance(first_entry[0], int):
                entry_id = first_entry[0]

        if entry_id is None:
            continue

        entry_key = f"entry.{entry_id}"
        sub_keys: list[str] = []
        if type_code == 10:
            sub_keys = [f"{entry_key}_hour", f"{entry_key}_minute"]
        elif type_code == 9:
            sub_keys = [f"{entry_key}_year", f"{entry_key}_month", f"{entry_key}_day"]

        fields.append(
            {
                "title": str(title).strip(),
                "type_code": type_code,
                "type_name": type_name,
                "entry_key": entry_key,
                "sub_keys": sub_keys,
            }
        )

    return fields


def fetch_and_inspect(url: str) -> tuple[list[dict[str, Any]], bool]:
    """Fetch a Google Form URL and return (fields, requires_signin)."""
    with httpx.Client(timeout=15.0, follow_redirects=False) as client:
        resp = client.get(url, headers={"User-Agent": "Mozilla/5.0"})

    if resp.status_code in {301, 302, 303, 307, 308}:
        location = resp.headers.get("location", "")
        if "accounts.google.com" in location:
            return [], True
        raise RuntimeError(f"Form URL redirected to {location} (HTTP {resp.status_code}).")

    resp.raise_for_status()
    return parse_form_html(resp.text), False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Parse entry.<ID> field keys from a Google Form viewform URL."
    )
    parser.add_argument("url", help="Public Google Form viewform URL")
    args = parser.parse_args(argv)

    try:
        fields, requires_signin = fetch_and_inspect(args.url)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if requires_signin:
        print(
            "This Google Form requires Google sign-in (redirected to accounts.google.com).\n"
            "To inspect its entry IDs, open the form in your browser while signed in,\n"
            "click the three-dot menu -> 'Get pre-filled link', or inspect the page source\n"
            "for FB_PUBLIC_LOAD_DATA_. Set DOCTOR_FORM_SUBMIT_MODE=prefill_link in .env."
        )
        return 2

    if not fields:
        print("No fillable fields found in form.")
        return 0

    print(f"Found {len(fields)} form field(s):\n")
    for idx, field in enumerate(fields, start=1):
        print(f"{idx}. {field['title']} ({field['type_name']})")
        print(f"   Key: {field['entry_key']}")
        if field["sub_keys"]:
            print(f"   Split keys (for direct_post): {', '.join(field['sub_keys'])}")

    print("\nExample DOCTOR_FORM_FIELD_MAP skeleton:")
    example_map = {f"field_{i}": f["entry_key"] for i, f in enumerate(fields, start=1)}
    print(json.dumps(example_map, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
