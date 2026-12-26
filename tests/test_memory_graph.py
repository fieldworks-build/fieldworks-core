"""Tests for the LadybugDB graph client."""

import pytest


def test_schema_creates_empty_facility_table(graph_client):
    result = graph_client.query_graph("MATCH (n:Facility) RETURN count(n) AS c")
    assert result[0]["c"] == 0


def test_schema_does_not_seed_topology_data(graph_client):
    assert graph_client.get_topology() == []


def test_record_and_retrieve_incident(graph_client, wtp_seed_path):
    graph_client.load_cypher_file(wtp_seed_path)

    incident_id = graph_client.record_incident(
        session_id="s1",
        equipment_id="RawWater_01",
        diagnosis="Suction starvation suspected.",
        confidence=0.8,
        status="anomaly_detected",
        fault_mode_id="pump_suction_starvation",
    )
    assert incident_id

    history = graph_client.get_equipment_history("RawWater_01")
    assert len(history["incidents"]) == 1
    assert history["incidents"][0]["diagnosis"] == "Suction starvation suspected."
    assert history["incidents"][0]["fault_mode"] == "Suction Starvation"


def test_record_observation(graph_client, wtp_seed_path):
    graph_client.load_cypher_file(wtp_seed_path)

    graph_client.record_observation(
        session_id="s1",
        equipment_id="UV_01",
        text="Lamp hours approaching threshold.",
        confidence=0.9,
        specialist="treatment",
    )
    history = graph_client.get_equipment_history("UV_01")
    assert len(history["observations"]) == 1
    assert history["observations"][0]["text"] == "Lamp hours approaching threshold."


def test_link_incident_precedes(graph_client, wtp_seed_path):
    graph_client.load_cypher_file(wtp_seed_path)

    a = graph_client.record_incident(
        "s1", "RawWater_01", "Cavitation.", 0.7, "fault_detected"
    )
    b = graph_client.record_incident(
        "s1", "RawWater_01", "Bearing wear.", 0.6, "fault_detected"
    )
    graph_client.link_incident_precedes(a, b, hours_apart=6.5)

    rows = graph_client.query_graph(
        "MATCH (a:Incident {id: $a})-[p:PRECEDES]->(b:Incident {id: $b})"
        " RETURN p.hours_apart AS hours_apart",
        {"a": a, "b": b},
    )
    assert rows[0]["hours_apart"] == 6.5


def test_query_graph_rejects_write_keywords(graph_client):
    with pytest.raises(ValueError):
        graph_client.query_graph("CREATE (:Facility {id: 'x'})")


def test_query_graph_accepts_parameters(graph_client, wtp_seed_path):
    graph_client.load_cypher_file(wtp_seed_path)
    rows = graph_client.query_graph(
        "MATCH (e:Equipment {id: $id}) RETURN e.name AS name", {"id": "RawWater_01"}
    )
    assert rows[0]["name"] == "Raw Water Pump 1"


def test_get_writable_attributes(graph_client, wtp_seed_path):
    graph_client.load_cypher_file(wtp_seed_path)
    writable = graph_client.get_writable_attributes()
    assert any(a["attribute"] == "Setpoint" for a in writable)


def test_aggregate_specialist_query_dedups_fault_modes():
    from fieldworks.memory.graph import aggregate_specialist_query

    rows = [
        {
            "process_area": "Raw Water Intake",
            "area_context": "context",
            "equipment": "RawWater_01",
            "equipment_notes": "",
            "equipment_type": "Centrifugal Pump",
            "attribute": "Flow",
            "units": "L/min",
            "data_type": "numeric",
            "normal_min": 180.0,
            "normal_max": 350.0,
            "normal_state": None,
            "allowed_values": None,
            "normal_values": None,
            "tag_id": "Plant/WTP/Pump/RawWater_01/Flow",
            "binding_confidence": "verified",
            "fault_mode": "Cavitation",
            "fault_severity": "warning",
            "fault_description": "desc",
        },
        {
            "process_area": "Raw Water Intake",
            "area_context": "context",
            "equipment": "RawWater_01",
            "equipment_notes": "",
            "equipment_type": "Centrifugal Pump",
            "attribute": "Pressure",
            "units": "bar",
            "data_type": "numeric",
            "normal_min": 3.5,
            "normal_max": 8.5,
            "normal_state": None,
            "allowed_values": None,
            "normal_values": None,
            "tag_id": "Plant/WTP/Pump/RawWater_01/Pressure",
            "binding_confidence": "verified",
            "fault_mode": "Cavitation",
            "fault_severity": "warning",
            "fault_description": "desc",
        },
    ]
    result = aggregate_specialist_query(rows)
    assert len(result["equipment"]) == 1
    assert len(result["equipment"][0]["fault_modes"]) == 1
    assert len(result["equipment"][0]["attributes"]) == 2


def test_get_specialist_context_via_seed(seeded_graph_client):
    rows = seeded_graph_client.get_specialist_context("intake")

    from fieldworks.memory.graph import aggregate_specialist_query

    ctx = aggregate_specialist_query(rows)
    assert ctx["area"] == "Raw Water Intake"
    assert len(ctx["equipment"]) == 2


def test_seed_produces_expected_topology(seeded_graph_client):
    topology = seeded_graph_client.get_topology()
    equipment_ids = {row["equipment"] for row in topology}
    assert equipment_ids == {
        "RawWater_01",
        "RawWater_02",
        "HighService_01",
        "HighService_02",
        "UV_01",
        "UV_02",
        "Chlorine_01",
        "Fluoride_01",
        "Clarifier_01",
        "FinishedWater_01",
    }


# ── A unit by its ID or its name (gh-67) ──────────────────────────────────
#
# The seed file above uses names as IDs. A graph filled from a topology has
# both: ID "raw_water_pump_1", name "Raw Water Pump 1". Agents use the name.

UNIT, NAME = "raw_water_pump_1", "Raw Water Pump 1"


@pytest.fixture
def plant(graph_client, wtp_topology):
    from fieldworks.topology.seeder import seed_topology

    seed_topology(wtp_topology, graph_client)
    return graph_client


def _incident(graph, unit, **kwargs):
    return graph.record_incident("s1", unit, "worn", 0.8, "fault_detected", **kwargs)


def _observation(graph, unit):
    return graph.record_observation("s1", unit, "noisy", 0.9, "intake")


def _recorded(graph):
    return [
        graph.query_graph(f"MATCH (n:{label}) RETURN count(n) AS c")[0]["c"]
        for label in ("Incident", "Observation")
    ]


def _rename(graph, unit, name):
    graph.execute_write(
        "MATCH (e:Equipment {id: $id}) SET e.name = $name", {"id": unit, "name": name}
    )


@pytest.mark.parametrize("recorded_as", [UNIT, NAME])
@pytest.mark.parametrize("asked_as", [UNIT, NAME])
def test_history_by_id_or_name(plant, recorded_as, asked_as):
    _incident(plant, recorded_as)
    _observation(plant, recorded_as)
    history = plant.get_equipment_history(asked_as)
    assert [i["diagnosis"] for i in history["incidents"]] == ["worn"]
    assert [o["text"] for o in history["observations"]] == ["noisy"]
    assert history["equipment_id"] == UNIT
    assert history["equipment_name"] == NAME


@pytest.mark.parametrize("use", [_incident, _observation])
def test_recording_on_an_unknown_unit_raises_and_saves_nothing(plant, use):
    with pytest.raises(LookupError, match="Pump 99"):
        use(plant, "Pump 99")
    assert _recorded(plant) == [0, 0]


@pytest.mark.parametrize("use", [_incident, _observation])
def test_a_shared_name_raises_and_saves_nothing(plant, use):
    _rename(plant, "raw_water_pump_2", NAME)
    with pytest.raises(LookupError, match="raw_water_pump_1.*raw_water_pump_2"):
        use(plant, NAME)
    assert _recorded(plant) == [0, 0]


def test_history_of_an_unknown_unit_raises(plant):
    """An empty history would read as "nothing ever happened to it"."""
    with pytest.raises(LookupError, match="Pump 99"):
        plant.get_equipment_history("Pump 99")


def test_an_id_wins_over_another_units_name(plant):
    _rename(plant, "raw_water_pump_2", UNIT)
    _incident(plant, UNIT)
    assert len(plant.get_equipment_history(UNIT)["incidents"]) == 1
    assert plant.get_equipment_history("raw_water_pump_2")["incidents"] == []


def test_an_incident_is_linked_to_its_fault_mode(plant):
    _incident(plant, NAME, fault_mode_id="centrifugal_pump::cavitation")
    (incident,) = plant.get_equipment_history(NAME)["incidents"]
    assert incident["fault_mode"] == "Cavitation"


def test_an_unknown_fault_mode_raises_and_saves_nothing(plant):
    with pytest.raises(LookupError, match="melted"):
        _incident(plant, NAME, fault_mode_id="melted")
    assert _recorded(plant) == [0, 0]


@pytest.mark.parametrize("which", ["first", "second"])
def test_linking_an_unknown_incident_raises(plant, which):
    known = _incident(plant, UNIT)
    pair = ("missing", known) if which == "first" else (known, "missing")
    with pytest.raises(LookupError, match="missing"):
        plant.link_incident_precedes(*pair, hours_apart=1.0)
