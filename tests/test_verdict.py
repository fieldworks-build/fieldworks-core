"""fieldworks.agents.verdict — the FINDINGS/SUMMARY output contract (spec Part III).

Parser cases ported from waterworks-ai's tests/test_verdict.py, including the
gh-25 inputs: a model that bolds its labels and leaves a blank line before
"Key points:" used to parse in one place and not another.
"""

import pytest

from fieldworks.agents import verdict

SUMMARY = (
    "SUMMARY:\n"
    "Status: Fault Detected\n"
    "Overview: RawWater_01 shows suction starvation.\n"
    "Key points:\n"
    "- Flow near zero\n"
    "- Pressure dropping\n"
    "\n"
    "Detailed reasoning follows..."
)
FINDINGS = (
    "Checked the pump.\n\n"
    "FINDINGS:\n"
    "Status: Anomaly Detected\n"
    "Confidence: 0.72\n"
    "Key observations:\n"
    "- Vibration elevated\n"
    "- Flow steady"
)


def test_summary_block():
    v = verdict.parse(SUMMARY)
    assert v["kind"] == "summary"
    assert v["status"] == "Fault Detected"
    assert v["overview"] == "RawWater_01 shows suction starvation."
    assert v["points"] == ["Flow near zero", "Pressure dropping"]
    assert v["confidence"] is None
    assert v["block"] == SUMMARY.split("\n\n")[0]


def test_findings_block():
    v = verdict.parse(FINDINGS)
    assert (v["kind"], v["status"], v["confidence"]) == (
        "findings",
        "Anomaly Detected",
        0.72,
    )
    assert v["points"] == ["Vibration elevated", "Flow steady"]
    assert v["block"] == FINDINGS[FINDINGS.index("FINDINGS:") :]


@pytest.mark.parametrize(
    "text",
    [
        # gh-25: bold labels and a blank line before the list
        "SUMMARY:\n**Status:** Fault Detected\n**Overview:** Starving.\n\n"
        "**Key points:**\n- Flow near zero\n\nMore",
        "SUMMARY:\n**Status: Fault Detected**\n**Overview: Starving.**\n"
        "Key points:\n- Flow near zero\n",
        "**SUMMARY:**\nstatus: fault detected.\noverview: Starving.\n"
        "key points:\n* Flow near zero\n",
        "SUMMARY:\r\nStatus: Fault Detected\r\nOverview: Starving.\r\n"
        "Key points:\r\n- Flow near zero\r\n",
    ],
    ids=["bold-labels-blank-line", "bold-lines", "lowercase-star-bullets", "crlf"],
)
def test_formatting_variants_parse_the_same(text):
    v = verdict.parse(text)
    assert (v["status"], v["overview"], v["points"]) == (
        "Fault Detected",
        "Starving.",
        ["Flow near zero"],
    )


def test_summary_without_points():
    v = verdict.parse("SUMMARY:\nStatus: Normal\nOverview: Quiet.\n\nRest of answer.")
    assert v["points"] == [] and v["overview"] == "Quiet."


@pytest.mark.parametrize("status", ["Degraded", "Normality", "Unknown"])
def test_unknown_status_is_not_a_verdict(status):
    """1.7.0 kept an unknown status verbatim (test_unknown_status_is_kept_verbatim);
    #53 makes status always one of STATUSES, so the block is not a verdict,
    like one missing its status: unknown, never Normal (spec Part III)."""
    assert verdict.parse(f"SUMMARY:\nStatus: {status}\nOverview: Hmm.\n") is None


@pytest.mark.parametrize(
    "text",
    [
        "Just chatting, nothing to report.",
        "SUMMARY:\nOverview: no status line\n",
        "FINDINGS:\nStatus: Normal\nKey observations:\n- missing confidence\n",
        "SUMMARY:\nStatus: Normal\n",  # no overview
    ],
)
def test_incomplete_or_absent_blocks(text):
    assert verdict.parse(text) is None


def test_last_block_wins():
    first = "FINDINGS:\nStatus: Normal\nConfidence: 0.5\nKey observations:\n- a\n\n"
    v = verdict.parse(first + FINDINGS)
    assert v["status"] == "Anomaly Detected"


def test_streaming_waits_for_the_block_to_close():
    open_list = "SUMMARY:\nStatus: Normal\nOverview: Ok.\nKey points:\n- partial"
    assert verdict.parse(open_list, final=False) is None
    assert verdict.parse(open_list, final=True)["points"] == ["partial"]
    assert verdict.parse(open_list + "\n\nMore", final=False)["points"] == ["partial"]


def test_parsed_verdict_has_no_stream_event_fields():
    """The {"type": "verdict"} event wrapper is the host's stream shape."""
    assert "type" not in verdict.parse(SUMMARY)


@pytest.mark.parametrize(
    "status,known",
    [("Normal", True), ("Fault Detected", True), ("Degraded", False), ("", False)],
)
def test_is_known_status(status, known):
    assert verdict.is_known_status(status) is known


@pytest.mark.parametrize(
    "statuses,expected",
    [
        ([], "Normal"),
        (["Normal", "Anomaly Detected"], "Anomaly Detected"),
        (["Fault Detected", "Normal"], "Fault Detected"),
        (["Normal", "Degraded"], "Anomaly Detected"),  # unknown is never Normal
    ],
)
def test_most_severe_status(statuses, expected):
    assert verdict.most_severe_status(statuses) == expected


def test_templates_round_trip_through_the_parser():
    """A model that fills in the templates literally produces a verdict."""
    findings = verdict.FINDINGS_BLOCK.replace(
        "Normal | Anomaly Detected | Fault Detected", "Normal"
    ).replace("0.0–1.0", "0.9")
    summary = verdict.SUMMARY_BLOCK.replace(
        "Normal | Anomaly Detected | Fault Detected", "Normal"
    )
    assert verdict.parse(findings)["kind"] == "findings"
    assert verdict.parse(summary)["kind"] == "summary"


def test_specialist_prompt_ends_with_the_findings_instruction(wtp_topology):
    from fieldworks.agents import build_specialist_prompt

    area = wtp_topology.process_areas[0].id
    prompt = build_specialist_prompt(area, wtp_topology)
    assert prompt.endswith(verdict.FINDINGS_BLOCK)
    assert prompt.count("FINDINGS:") == 1


def test_orchestrator_prompt_carries_the_summary_instruction(wtp_topology):
    from fieldworks.agents import build_orchestrator_system, build_specialists

    prompt = build_orchestrator_system(build_specialists(wtp_topology), wtp_topology)
    assert verdict.SUMMARY_BLOCK in prompt
    assert prompt.count("SUMMARY:") == 1


def test_enterprise_prompt_uses_the_shared_summary_template():
    from fieldworks.agents import build_enterprise_system
    from fieldworks.enterprise import EnterpriseConfig

    config = EnterpriseConfig.model_validate(
        {"enterprise": {"name": "E"}, "regions": []}
    )
    assert verdict.SUMMARY_BLOCK in build_enterprise_system(config)


# ── Streaming: chunk boundaries (#52) ─────────────────────────────────────────
# A chunk that ends at a newline used to look like a blank line, closing the
# block before its list arrived. Mid-stream, only complete lines after a block
# can close it; final=True is unchanged.

STREAM_FINDINGS = (
    "FINDINGS:\n"
    "Status: Anomaly Detected\n"
    "Confidence: 0.7\n"
    "\n"
    "Key observations:\n"
    "- Vibration elevated\n"
    "- Flow steady\n"
)
STREAM_SUMMARY = (
    "SUMMARY:\n"
    "Status: Fault Detected\n"
    "Overview: Pump starving.\n"
    "Key points:\n"
    "- Flow near zero\n"
    "- Pressure dropping\n"
)


def _cuts(block: str) -> list[str]:
    """The block cut after each of its lines, plus once mid-bullet."""
    cuts = [block[: i + 1] for i, ch in enumerate(block) if ch == "\n"]
    first_bullet = block.index("- ") + 6
    return cuts + [block[:first_bullet]]


@pytest.mark.parametrize("block", [STREAM_FINDINGS, STREAM_SUMMARY])
def test_stream_cut_never_closes_a_block(block):
    for cut in _cuts(block):
        assert verdict.parse(cut, final=False) is None, repr(cut)


@pytest.mark.parametrize(
    "block, points",
    [
        (STREAM_FINDINGS, ["Vibration elevated", "Flow steady"]),
        (STREAM_SUMMARY, ["Flow near zero", "Pressure dropping"]),
    ],
)
def test_stream_reports_the_block_once_a_line_closes_it(block, points):
    v = verdict.parse(block + "\nM", final=False)
    assert v is not None and v["points"] == points


def test_stream_overview_only_summary_waits_for_the_line_after_the_blank():
    """With no list yet, the blank line might be the one allowed before
    "Key points:", so only the complete line after it decides."""
    head = "SUMMARY:\nStatus: Normal\nOverview: Quiet.\n\n"
    assert verdict.parse(head, final=False) is None
    assert verdict.parse(head + "Key po", final=False) is None
    v = verdict.parse(head + "Rest of the answer.\n", final=False)
    assert v is not None and v["overview"] == "Quiet." and v["points"] == []


# What 1.7.0 returned with final=True at each newline cut, written out.
FINAL_AT_CUTS = {
    STREAM_FINDINGS: [
        None,
        None,
        ("Anomaly Detected", []),
        ("Anomaly Detected", []),
        ("Anomaly Detected", []),
        ("Anomaly Detected", ["Vibration elevated"]),
        ("Anomaly Detected", ["Vibration elevated", "Flow steady"]),
    ],
    STREAM_SUMMARY: [
        None,
        None,
        ("Fault Detected", []),
        ("Fault Detected", []),
        ("Fault Detected", ["Flow near zero"]),
        ("Fault Detected", ["Flow near zero", "Pressure dropping"]),
    ],
}


@pytest.mark.parametrize("block", [STREAM_FINDINGS, STREAM_SUMMARY])
def test_final_is_unchanged_at_every_cut(block):
    cuts = [block[: i + 1] for i, ch in enumerate(block) if ch == "\n"]
    got = []
    for cut in cuts:
        v = verdict.parse(cut, final=True)
        got.append(v and (v["status"], v["points"]))
    assert got == FINAL_AT_CUTS[block]


# ── Status qualifiers and nested bullets (#53) ────────────────────────────────
# A model wrote its whole answer inside FINDINGS (waterworks-ai session 217):
# a qualified status and nested sub-bullets, all accepted as the verdict.

WHOLE_ANSWER = (
    "FINDINGS:\n"
    "Status: Normal (recovered from an earlier fault episode)\n"
    "Confidence: 0.8\n"
    "Key observations:\n"
    "- **Current readings, all good quality:**\n"
    "  - Flow is 258.36 L/min, inside the normal band.\n"
    "  - Power is 43.12 kW.\n"
    "- **Earlier episode (about 17:19 to 18:00 UTC):**\n"
    "  - Flow fell to about 126 L/min.\n"
    "\n"
    "Recommended follow-up: watch the Running tag."
)


@pytest.mark.parametrize(
    "raw, status, note",
    [
        ("Normal", "Normal", None),
        (
            "Normal (recovered from an earlier fault episode)",
            "Normal",
            "recovered from an earlier fault episode",
        ),
        ("Fault Detected — pump tripped", "Fault Detected", "pump tripped"),
        ("**Anomaly Detected**: vibration", "Anomaly Detected", "vibration"),
        ("anomaly detected.", "Anomaly Detected", None),
    ],
)
def test_status_with_a_qualifier_keeps_the_status_and_the_note(raw, status, note):
    v = verdict.parse(f"FINDINGS:\nStatus: {raw}\nConfidence: 0.5\n")
    assert (v["status"], v["status_note"]) == (status, note)


def test_an_unknown_status_falls_back_to_an_earlier_block():
    good = "FINDINGS:\nStatus: Normal\nConfidence: 0.9\nKey observations:\n- ok\n\n"
    bad = "FINDINGS:\nStatus: Mostly fine\nConfidence: 0.9\n"
    v = verdict.parse(good + "Then later:\n" + bad)
    assert v["status"] == "Normal" and v["points"] == ["ok"]


def test_nested_bullets_stay_in_the_block_but_are_not_points():
    v = verdict.parse(WHOLE_ANSWER)
    assert v["status"] == "Normal"
    assert v["points"] == [
        "**Current readings, all good quality:**",
        "**Earlier episode (about 17:19 to 18:00 UTC):**",
    ]
    assert v["block"].endswith("  - Flow fell to about 126 L/min.")


def test_wrapped_bullet_text_is_not_a_point():
    v = verdict.parse(
        "FINDINGS:\nStatus: Normal\nConfidence: 0.9\nKey observations:\n"
        "- Flow is steady at about 300 L/min,\n"
        "  well inside the normal band.\n"
        "- Power tracks flow.\n"
    )
    assert v["points"] == [
        "Flow is steady at about 300 L/min, well inside the normal band.",
        "Power tracks flow.",
    ]


@pytest.mark.parametrize(
    "instruction", [verdict.FINDINGS_INSTRUCTION, verdict.SUMMARY_INSTRUCTION]
)
def test_instructions_ask_for_a_short_closing_block(instruction):
    assert "Status is exactly one of the three values" in instruction
    assert "one-line bullets" in instruction
    assert "no sub-bullets" in instruction


# ── Follow-up turns (#51) ─────────────────────────────────────────────────────


def test_follow_up_instruction_names_both_cases_that_carry_a_block():
    text = " ".join(verdict.FOLLOW_UP_INSTRUCTION.split())
    assert "changes the status last reported" in text
    assert "asks for a new diagnosis or overview" in text
    assert "Otherwise write no block" in text
    assert "takes precedence" in text


def test_follow_up_instruction_is_exported_and_holds_no_block():
    from fieldworks import agents

    assert agents.FOLLOW_UP_INSTRUCTION is verdict.FOLLOW_UP_INSTRUCTION
    assert verdict.parse(verdict.FOLLOW_UP_INSTRUCTION) is None
    # No template to copy out by reflex.
    assert "Status:" not in verdict.FOLLOW_UP_INSTRUCTION


# ── Affected units (#70) ──────────────────────────────────────────────────────


def _with_units(line, status="Fault Detected"):
    return (
        f"FINDINGS:\nStatus: {status}\nConfidence: 0.9\n{line}"
        "Key observations:\n- Lamp intensity is 8%.\n"
    )


@pytest.mark.parametrize(
    "line, units",
    [
        ("Affected units: UV_01\n", ["UV_01"]),
        ("Affected units: UV_01, UV_02\n", ["UV_01", "UV_02"]),
        ("**Affected units:** **UV_01**, `UV_02`\n", ["UV_01", "UV_02"]),
        ("affected units: [UV_01]\n", ["UV_01"]),
        (
            "Affected units: UV_01 (lamp failure, urgent); Pump 2.\n",
            ["UV_01", "Pump 2"],
        ),
        ("Affected units: UV_01, UV_01\n", ["UV_01"]),
        ("Affected units: none\n", []),
        ("Affected units: None.\n", []),
        ("Affected units:\n", []),
        ("", None),
    ],
)
def test_affected_units(line, units):
    v = verdict.parse(_with_units(line))
    assert v["units"] == units
    assert v["points"] == ["Lamp intensity is 8%."]


@pytest.mark.parametrize("line", ["Affected units: UV_01, UV_02\n", ""])
def test_a_normal_verdict_has_no_affected_units(line):
    assert verdict.parse(_with_units(line, "Normal"))["units"] == []


def test_a_summary_has_no_units():
    assert verdict.parse(SUMMARY)["units"] is None


def test_a_streamed_units_line_is_part_of_the_block():
    text = _with_units("Affected units: UV_01\n")
    cut = text.index("UV_01") + 2  # "Affected units: UV"
    assert verdict.parse(text[:cut], final=False) is None
    assert verdict.parse(text + "\n", final=False)["units"] == ["UV_01"]


def test_the_findings_template_asks_for_the_affected_units():
    assert "\nAffected units: " in verdict.FINDINGS_BLOCK
    assert "Affected units" not in verdict.SUMMARY_BLOCK
    text = " ".join(verdict.FINDINGS_INSTRUCTION.split())
    assert "Affected units" in text and "not units that are healthy" in text


# ── Markdown headings and blank lines (#74) ───────────────────────────────────
# 9 of 1,091 answers from Haiku 4.5 held a complete block that parse() refused.

FIELDS = (
    "Status: Fault Detected\n"
    "Confidence: 0.95\n"
    "Affected units: UV_02\n"
    "Key observations:\n"
    "- Intensity 2%\n"
    "- UV_01 is healthy"
)
SPACED = FIELDS.replace("\nC", "\n\nC").replace("\nA", "\n\nA").replace("\nK", "\n\nK")
BOLD_SPACED = (
    "**Status: Fault Detected**\n\n"
    "**Confidence: 0.95**\n\n"
    "**Affected units: UV_02**\n\n"
    "**Key observations:**\n"
    "- Intensity 2%\n"
    "- UV_01 is healthy"
)


@pytest.mark.parametrize(
    "block",
    [
        "## FINDINGS:\n" + FIELDS,
        "### **Findings:**\n" + FIELDS,
        "FINDINGS:\n\n" + FIELDS,
        "**FINDINGS:**\n\n" + SPACED,
        "## FINDINGS:\n" + BOLD_SPACED,
    ],
    ids=["heading", "bold-heading", "blank-after-header", "spaced", "all-of-it"],
)
def test_a_complete_block_parses_however_it_is_spaced(block):
    plain = verdict.parse("FINDINGS:\n" + FIELDS)
    v = verdict.parse(f"The lamp has failed.\n\n{block}\n\nReplace it.")
    assert v is not None
    assert {**v, "block": ""} == {**plain, "block": ""}
    assert v["block"] == block


def test_a_summary_under_a_heading_leaves_the_rest_of_the_answer():
    block = "## SUMMARY:\n\nStatus: Normal\n\nOverview: All quiet."
    v = verdict.parse(block + "\n\n## Intake\nConfidence: 0.9 in both pumps.")
    assert v is not None and v["block"] == block
    assert v["overview"] == "All quiet." and v["confidence"] is None


@pytest.mark.parametrize(
    "text",
    [
        "## FINDINGS:\nThe pump is fine.\n\nStatus: Normal\nConfidence: 0.9",
        "FINDINGS:\n\n\nStatus: Normal\nConfidence: 0.9",  # two blank lines
        "FINDINGS:\n\nThe pump is fine.\nStatus: Normal\nConfidence: 0.9",
        "#FINDINGS:\nStatus: Normal\nConfidence: 0.9",  # a tag, not a heading
    ],
)
def test_what_still_is_not_a_block(text):
    assert verdict.parse(text) is None


@pytest.mark.parametrize(
    "after",
    [
        "Status: Fault Detected",  # a field the block already has
        "Confidence: 0.2 for the pump alone",
        "Overview: a SUMMARY field",
    ],
)
def test_a_blank_line_ends_a_block_that_has_the_next_field(after):
    block = "FINDINGS:\nStatus: Normal\nConfidence: 0.9"
    v = verdict.parse(f"{block}\n\n{after}")
    assert v["block"] == block
    assert (v["status"], v["confidence"]) == ("Normal", 0.9)


def test_a_summary_does_not_take_a_findings_field_after_a_blank_line():
    block = "SUMMARY:\nStatus: Normal\nOverview: All quiet."
    v = verdict.parse(f"{block}\n\nConfidence: 0.9")
    assert v["block"] == block and v["confidence"] is None


@pytest.mark.parametrize("fields", [SPACED, BOLD_SPACED])
def test_a_spaced_block_is_not_reported_while_it_streams(fields):
    block = "## FINDINGS:\n\n" + fields + "\n"
    for cut in range(len(block) + 1):
        assert verdict.parse(block[:cut], final=False) is None, repr(block[:cut])
    v = verdict.parse(block + "\nM", final=False)
    assert v is not None and v["points"] == ["Intensity 2%", "UV_01 is healthy"]
