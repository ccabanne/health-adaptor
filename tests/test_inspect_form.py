from __future__ import annotations

import json

from scripts.inspect_form import parse_form_html


def test_parse_form_html_extracts_entries_and_split_hints():
    load_data = [
        None,
        [
            "Daily Check-in",
            [
                [10, "Sleep Section", None, 6, None],
                [11, "Bedtime", None, 10, [[111, None, 1]]],
                [12, "Hours Slept", None, 0, [[333, None, 1]]],
                [13, "Notes; include mood", None, 1, [[555, None, 0]]],
                [14, "Date", None, 9, [[777, None, 1]]],
            ],
        ],
    ]
    html = f"<html><script>var FB_PUBLIC_LOAD_DATA_ = {json.dumps(load_data)};</script></html>"

    fields = parse_form_html(html)
    assert len(fields) == 4
    assert fields[0] == {
        "title": "Bedtime",
        "type_code": 10,
        "type_name": "Time",
        "entry_key": "entry.111",
        "sub_keys": ["entry.111_hour", "entry.111_minute"],
    }
    assert fields[1]["entry_key"] == "entry.333"
    assert fields[1]["type_name"] == "Short Answer"
    assert fields[2]["title"] == "Notes; include mood"
    assert fields[2]["entry_key"] == "entry.555"
    assert fields[3]["entry_key"] == "entry.777"
    assert fields[3]["sub_keys"] == ["entry.777_year", "entry.777_month", "entry.777_day"]
