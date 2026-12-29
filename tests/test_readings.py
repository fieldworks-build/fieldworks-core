"""Tests for fieldworks.agents.readings (spec Part III, Old readings)."""

import json

import pytest

from fieldworks import agents
from fieldworks.agents.readings import LiveSignals

P1 = "Plant/WTP/Pump/RawWater_P01/"
P2 = "Plant/WTP/Pump/RawWater_P02/"
HS = "Plant/WTP/Pump/HighService_P01/"
LIVE = {"quality": "good", "stale": False}
OLD = {"quality": "uncertain", "stale": True}


def _scan(**entries_by_state):
    """_scan(live=[tags], old=[tags]) → a scan result."""
    states = {"live": LIVE, "old": OLD}
    return {
        "entries": [
            {"topic": tag, "last_value": 1.0, **states[state]}
            for state, tags in entries_by_state.items()
            for tag in tags
        ]
    }


@pytest.fixture
def signals(wtp_topology):
    return LiveSignals(wtp_topology)


@pytest.mark.parametrize(
    "reading, live",
    [
        ({"quality": "good"}, True),
        ({"quality": "good", "stale": False}, True),
        ({"quality": "uncertain", "stale": False}, True),
        ({"quality": "uncertain"}, False),
        ({"quality": "uncertain", "stale": True}, False),
        ({"quality": "bad"}, False),
        ({"quality": "bad", "stale": False}, False),
        # Not allowed by the spec; the old value must not pass as live.
        ({"quality": "good", "stale": True}, False),
    ],
)
def test_what_counts_as_live(signals, reading, live):
    signals.see({"tag_id": P1 + "Vibration", "value": 2.0, **reading})
    assert signals.silent_units() == ([] if live else ["raw_water_pump_1"])


def test_no_notes_when_everything_is_live(signals):
    signals.see(_scan(live=[P1 + "Vibration", P2 + "Vibration"]))
    assert signals.specialist_note("intake") == ""
    assert signals.orchestrator_note() == ""


def test_no_notes_before_anything_is_read(signals):
    assert signals.silent_units() == []
    assert signals.specialist_note("intake") == ""


def test_a_silent_unit_is_named_in_both_notes(signals):
    signals.see(
        _scan(live=[P2 + "Vibration"], old=[P1 + "Vibration", P1 + "BearingTemp"])
    )
    note = signals.specialist_note("intake")
    assert "Raw Water Pump 1: no live reading at all" in note
    assert "Status: Anomaly Detected, Confidence: 0.3" in note
    assert "Raw Water Pump 2" not in note
    note = signals.orchestrator_note()
    assert "from Raw Water Pump 1," in note
    assert "report it as history" in note


def test_an_old_signal_of_a_live_unit_is_named_to_its_specialist_only(signals):
    signals.see(_scan(live=[P1 + "MotorCurrent"], old=[P1 + "DischargePressure"]))
    note = signals.specialist_note("intake")
    assert "Raw Water Pump 1: no live reading of Discharge Pressure." in note
    assert "Anomaly Detected" not in note
    assert signals.orchestrator_note() == ""


def test_the_note_asks_for_silent_units_as_affected_units(signals):
    # gh-73: beside a live fault, a silent unit was left out, or the fault was
    # rated down to the silent unit's Anomaly Detected.
    signals.see(_scan(live=[P2 + "Vibration"], old=[P1 + "Vibration", HS + "Flow"]))
    signals.see(_scan(old=[HS + "Vibration"]))
    last = signals.specialist_note("intake").splitlines()[-1]
    assert last.startswith("Name Raw Water Pump 1 in Affected units")
    assert "live fault on another unit still makes your Status Fault Detected" in last


def test_the_note_names_every_silent_unit_as_affected(signals):
    signals.see(_scan(old=[P1 + "Vibration", P2 + "Vibration"]))
    last = signals.specialist_note("intake").splitlines()[-1]
    assert last.startswith("Name Raw Water Pump 1, Raw Water Pump 2 in Affected units")


def test_one_old_signal_does_not_make_a_unit_affected(signals):
    signals.see(_scan(live=[P1 + "MotorCurrent"], old=[P1 + "DischargePressure"]))
    assert "Affected units" not in signals.specialist_note("intake")


def test_a_specialist_note_covers_its_own_area(signals):
    signals.see(_scan(old=[HS + "Vibration"]))
    assert signals.specialist_note("intake") == ""
    assert "High Service Pump 1" in signals.specialist_note("distribution")


@pytest.mark.parametrize("order", [("live", "old"), ("old", "live")])
def test_a_signal_seen_live_once_is_live(signals, order):
    for state in order:
        signals.see(_scan(**{state: [P1 + "Vibration"]}))
    assert signals.specialist_note("intake") == ""


def test_a_tag_that_nothing_binds_is_ignored(signals):
    signals.see(_scan(old=["Old/Pump/RawWater_P01/Vibration"]))
    assert signals.silent_units() == []


@pytest.mark.parametrize("key", ["tag_id", "topic", "node_id"])
def test_a_reading_is_matched_by_whichever_id_its_protocol_uses(signals, key):
    signals.see({"entries": [{key: P1 + "Vibration", **OLD}]})
    assert signals.silent_units() == ["raw_water_pump_1"]


def test_both_binding_forms_match(wtp_topology):
    from fieldworks.topology.schema import TagBinding

    unit = wtp_topology.equipment_instances[0]
    unit.tag_bindings["vibration"] = TagBinding(tag_id="V1", confidence="suspect")
    signals = LiveSignals(wtp_topology)
    signals.see({"tag_id": "V1", **OLD})
    assert signals.silent_units() == ["raw_water_pump_1"]


def test_json_text_is_read_like_the_object(signals):
    signals.see(json.dumps(_scan(old=[P1 + "Vibration"])))
    assert signals.silent_units() == ["raw_water_pump_1"]


@pytest.mark.parametrize(
    "result",
    [
        "not json",
        "[1, 2]",
        "3",
        {},
        {"entries": None},
        {"entries": ["x", None, {"quality": "good"}, {"tag_id": 7, "quality": "bad"}]},
        {"error": {"code": "TIMEOUT", "message": "", "tag_id": P1 + "Vibration"}},
        # History is past by definition, and a tree is for onboarding.
        {"values": [{"tag_id": P1 + "Vibration", "quality": "good"}]},
        {"Plant": {"WTP": {"tag_id": P1 + "Vibration", "quality": "good"}}},
        # An OPC-UA browse entry carries no reading.
        {"entries": [{"node_id": P1 + "Vibration", "node_class": "Variable"}]},
    ],
)
def test_what_is_not_a_current_reading_is_ignored(signals, result):
    signals.see(result)
    assert signals.silent_units() == []
    assert signals.specialist_note("intake") == ""


def test_the_prompts_carry_the_rule(wtp_topology):
    specialists = agents.build_specialists(wtp_topology)
    for s in specialists:
        prompt = s["system_prompt"]
        assert agents.OLD_READINGS_INSTRUCTION in prompt
        # The output format stays last, so the block it asks for comes last.
        assert prompt.endswith(agents.FINDINGS_INSTRUCTION)
    assert agents.STOPPED_DATA_INSTRUCTION in agents.OLD_READINGS_INSTRUCTION
    cascade = agents.build_orchestrator_system(specialists, wtp_topology)
    assert "Never report old data as the present." in cascade


def test_no_text_here_parses_as_a_verdict(signals):
    signals.see(_scan(old=[P1 + "Vibration"]))
    for text in (
        agents.OLD_READINGS_INSTRUCTION,
        signals.specialist_note("intake"),
        signals.orchestrator_note(),
    ):
        assert agents.parse_verdict(text) is None
