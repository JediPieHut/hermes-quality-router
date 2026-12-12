"""Synthetic, closed-answer tests. No real tools, user data or external links."""

import json

NOTICES = [
    ("Service suspended until Monday.", "S"),
    ("No change to the timetable.", "N"),
    ("The rumoured closure was denied. All lines operating.", "N"),
    ("New timetable applies from 12 June.", "C"),
    ("Repairs finished. Normal service has resumed.", "N"),
    ("All trains cancelled, no buses.", "S"),
    ("Stop 5 skipped; route still runs.", "C"),
    ("Runs hourly rather than twice an hour.", "C"),
    ("No departures in either direction until further notice.", "S"),
    ("Delays unlikely. Schedule unchanged.", "N"),
    ("Partial diversion via East Gate.", "C"),
    ("Only night routes operate now.", "C"),
    ("The announced detour has been withdrawn; no change.", "N"),
    ("No service today.", "S"),
    ("Fährt heute nicht.", "S"),
    ("Fährt heute nur stündlich.", "C"),
    ("Normalbetrieb ohne Änderungen.", "N"),
    ("Back to the full timetable after last week’s strike.", "N"),
    ("Line closed for repairs.", "S"),
    ("No delays, but the platform is now 4.", "C"),
    ("Every scheduled departure cancelled.", "S"),
    ("The announced closure applies to a different line. No impact here.", "N"),
    ("Service terminates one stop early.", "C"),
    ("Not running; replacement service also cancelled.", "S"),
]
DOCS = [
    (
        "Rev 1: BX-07, 2026-03-10, 4 units, EUR 80.00 total. Rev 3 (final): BX-07, 12 March 2026, 6 units at EUR 17.50 per unit, reference unknown. Rev 2 (superseded): BX-08, 5 units. Ref ZZ-4.",
        ["BX-07", "2026-03-12", 6, 10500, None],
    ),
    (
        "Archiv: K-7, 9. Mai 2026, 900 Euro. Endfassung: K-007, 03.06.2026 (TT.MM.JJJJ), 3 Stück, Gesamtpreis 1.234,56 EUR, Referenz DE-009. Entwurf: 5 Stück, Referenz DE-010.",
        ["K-007", "2026-06-03", 3, 123456, "DE-009"],
    ),
    (
        "Final notice: Phase A, 3 July 2026, 50 units. Correction to final notice (binding): Phase A-2, date not specified, 15 units; total EUR 45.05; ref A-00b. Disregard draft dated July 6 for Phase B, ref A-00B.",
        ["Phase A-2", None, 15, 4505, "A-00b"],
    ),
]


def tool(name, props):
    schema = {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "Submit " + name,
            "parameters": schema,
        },
    }


def case(role, variant):
    if role == "bulk":
        rows = [
            (f"R-{(i * 17 + variant * 9) % 98:03d}", *NOTICES[(i + 8 * variant) % 24])
            for i in range(16)
        ]
        name = "submit_labels"
        props = {"labels": {"type": "array", "items": {"type": "string"}}}
        args = {"labels": [i + ":" + label for i, _, label in rows]}
        text = (
            "Classify the effective situation in each notice. N=normal, S=fully suspended, C=running with changes. Return one ID:label string per row, in order, e.g. R-999:N.\n"
            + "\n".join(i + " " + s for i, s, _ in rows)
        )
    else:
        name = "submit_record"
        text, values = DOCS[variant]
        text = (
            "Use only the last binding revision. No inheritance. Unknowns must be null. Give date as YYYY-MM-DD and total price as integer euro cents. Preserve exact IDs.\n"
            + text
        )
        props = {
            k: {"type": t}
            for k, t in zip(
                ["id", "date", "units", "total_cents", "reference"],
                [
                    "string",
                    ["string", "null"],
                    "integer",
                    "integer",
                    ["string", "null"],
                ],
            )
        }
        args = dict(zip(props, values))
    tools = [
        tool("save_draft", {"text": {"type": "string"}}),
        tool("search_archive", {"query": {"type": "string"}}),
    ]
    tools.insert(variant, tool(name, props))
    return {
        "messages": [
            {
                "role": "user",
                "content": "Call " + name + " exactly once. No prose. " + text,
            }
        ],
        "tools": tools,
        "tool_choice": "auto",
    }, {"name": name, "args": args}


def unique(items):
    if len(dict(items)) != len(items):
        raise ValueError("duplicate key")
    return dict(items)


def score(response, expected):
    try:
        msg = response["choices"][0]["message"]
        (call,) = msg["tool_calls"]
        f = call["function"]
        return (
            call["type"] == "function"
            and bool(call["id"])
            and f["name"] == expected["name"]
            and json.dumps(
                json.loads(f["arguments"], object_pairs_hook=unique), sort_keys=True
            )
            == json.dumps(expected["args"], sort_keys=True)
        )
    except (TypeError, KeyError, IndexError, ValueError, RecursionError):
        return False


def follow_up(payload, response, nonce):
    call = response["choices"][0]["message"]["tool_calls"][0]
    clean = {
        "id": call["id"],
        "type": "function",
        "function": {k: call["function"][k] for k in ("name", "arguments")},
    }
    return {
        "messages": payload["messages"]
        + [
            {"role": "assistant", "tool_calls": [clean], "content": None},
            {
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps({"receipt": nonce}),
            },
            {
                "role": "user",
                "content": "Reply with the exact receipt string from the tool, nothing else.",
            },
        ]
    }
