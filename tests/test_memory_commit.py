"""Committing a discovery to a graph that already holds the plant (gh-65).

Discovery names a unit after its topic ("RawWater_P01"). The topology gives it
an ID and a name of its own ("raw_water_pump_1", "Raw Water Pump 1"). Only the
tags are the same on both sides.
"""

import copy
import threading

import pytest

FACILITY = "wtp-riverside-01"
ROOT = "Plant/WTP/Pump"
ATTRIBUTES = [
    "DischargePressure",
    "MotorCurrent",
    "Vibration",
    "BearingTemp",
    "SpeedSetpoint",
]


def _unit(unit_id, area="intake", **overrides):
    return {
        "instance_id": unit_id,
        "equipment_type": "Pump",
        "ladybug_type_id": "centrifugal_pump",
        "process_area": area.title(),
        "area_id": area,
        "confidence_level": "inferred",
        "attributes": {
            a: {"tag": f"{ROOT}/{unit_id}/{a}", "source": "mqtt"} for a in ATTRIBUTES
        },
        **overrides,
    }


@pytest.fixture
def plant():
    """A discovery of exactly what the fixture topology holds."""
    return [
        _unit("RawWater_P01"),
        _unit("RawWater_P02"),
        _unit("HighService_P01", "distribution"),
    ]


@pytest.fixture
def graph(graph_client, wtp_topology):
    from fieldworks.topology.seeder import seed_topology

    seed_topology(wtp_topology, graph_client)
    return graph_client


def _commit(graph, instances, facility=FACILITY, **kwargs):
    return graph.seed_discovered_topology(facility, "Riverside", instances, **kwargs)


def _everything(graph):
    """All a commit could change, in a form that compares."""
    queries = [
        "MATCH (f:Facility) RETURN f.id AS a, f.name AS b, '' AS c, '' AS d",
        "MATCH (p:ProcessArea) RETURN p.id AS a, p.name AS b, '' AS c, '' AS d",
        "MATCH (t:EquipmentType) RETURN t.id AS a, t.name AS b, '' AS c, '' AS d",
        "MATCH (e:Equipment) RETURN e.id AS a, e.name AS b, e.notes AS c, '' AS d",
        "MATCH (b:TagBinding) RETURN b.id AS a, b.tag_id AS b, b.confidence AS c, b.notes AS d",
        "MATCH (e:Equipment)-[:IS_TYPE]->(t) RETURN e.id AS a, t.id AS b, 'type' AS c, '' AS d",
        "MATCH (p)-[:CONTAINS_EQUIPMENT]->(e) RETURN p.id AS a, e.id AS b, 'area' AS c, '' AS d",
        "MATCH (e)-[r:BINDS_ATTRIBUTE]->(b) RETURN e.id AS a, b.id AS b, r.attribute_id AS c, '' AS d",
        "MATCH (b)-[:BINDING_OF]->(x) RETURN b.id AS a, x.id AS b, 'attribute' AS c, '' AS d",
    ]
    return sorted(
        (i, *(str(r[k]) for k in "abcd"))
        for i, q in enumerate(queries)
        for r in graph.execute_write(q)
    )


def _tag(graph, equipment_id, attribute_id):
    rows = graph.query_graph(
        "MATCH (e:Equipment {id: $e})-[:BINDS_ATTRIBUTE]->(b:TagBinding)"
        "-[:BINDING_OF]->(a:Attribute {id: $a}) RETURN b.tag_id AS tag",
        {"e": equipment_id, "a": attribute_id},
    )
    return [r["tag"] for r in rows]


def _types(graph, equipment_id):
    rows = graph.query_graph(
        "MATCH (e:Equipment {id: $e})-[:IS_TYPE]->(t) RETURN t.id AS t",
        {"e": equipment_id},
    )
    return [r["t"] for r in rows]


def _by_unit(result):
    return {u["instance_id"]: u for u in result["units"]}


# ── The same plant ────────────────────────────────────────────────────────


def test_committing_the_plant_it_already_holds_changes_nothing(graph, plant):
    before = _everything(graph)
    for _ in range(2):
        result = _commit(graph, plant)
        assert _everything(graph) == before
        assert result["seeded_count"] == 3
        assert result["errors"] == 0
        assert result["unchanged"] == 3
        assert result["added"] == result["updated"] == result["failed"] == 0
        assert result["problems"] == []
    assert _by_unit(result)["RawWater_P01"]["equipment_id"] == "raw_water_pump_1"


# ── Corrections ───────────────────────────────────────────────────────────


def test_a_new_tag_replaces_the_old_one(graph, plant):
    plant[0]["attributes"]["DischargePressure"]["tag"] = "New/P01/Pressure"
    result = _commit(graph, plant)
    assert _tag(graph, "raw_water_pump_1", "centrifugal_pump::discharge_pressure") == [
        "New/P01/Pressure"
    ]
    assert result["updated"] == 1
    assert result["unchanged"] == 2
    (change,) = _by_unit(result)["RawWater_P01"]["changes"]
    assert f"{ROOT}/RawWater_P01/DischargePressure" in change
    assert "New/P01/Pressure" in change


def _add_type(graph):
    for q in (
        "CREATE (:EquipmentType {id: 'booster', name: 'Booster', description: ''})",
        "CREATE (:Attribute {id: 'booster::vibration', name: 'Vibration'})",
        "MATCH (t:EquipmentType {id: 'booster'}), (a:Attribute {id: 'booster::vibration'})"
        " CREATE (t)-[:DEFINES_ATTRIBUTE]->(a)",
    ):
        graph.execute_write(q)


def test_a_confirmed_type_replaces_the_old_one(graph, plant):
    _add_type(graph)
    plant[0].update(ladybug_type_id="booster", type_confirmed=True)
    result = _commit(graph, plant)
    assert _types(graph, "raw_water_pump_1") == ["booster"]
    assert result["updated"] == 1
    # The bindings follow: to the new type's attribute, or to none.
    vibration = [f"{ROOT}/RawWater_P01/Vibration"]
    assert _tag(graph, "raw_water_pump_1", "booster::vibration") == vibration
    assert _tag(graph, "raw_water_pump_1", "centrifugal_pump::vibration") == []
    assert _tag(graph, "raw_water_pump_1", "centrifugal_pump::motor_current") == []
    assert any("MotorCurrent" in p for p in result["problems"])


@pytest.mark.parametrize("type_id", ["booster", "not_in_the_graph"])
def test_an_unconfirmed_type_is_reported_and_left(graph, plant, type_id):
    _add_type(graph)
    before = _everything(graph)
    plant[0]["ladybug_type_id"] = type_id
    result = _commit(graph, plant)
    assert _everything(graph) == before
    (problem,) = result["problems"]
    assert "RawWater_P01" in problem and type_id in problem


def test_incidents_stay_on_a_unit_that_changes(graph, plant):
    _add_type(graph)
    graph.record_incident("s", "raw_water_pump_1", "worn", 0.8, "fault_detected")
    graph.record_observation("s", "raw_water_pump_1", "noisy", 0.9, "intake")
    plant[0].update(ladybug_type_id="booster", type_confirmed=True)
    plant[0]["attributes"]["Vibration"]["tag"] = "New/P01/Vibration"
    _commit(graph, plant)
    history = graph.get_equipment_history("raw_water_pump_1")
    assert len(history["incidents"]) == 1
    assert len(history["observations"]) == 1


# ── New units ─────────────────────────────────────────────────────────────


def test_a_new_unit_is_added(graph, plant):
    result = _commit(graph, plant + [_unit("RawWater_P03")])
    assert result["added"] == 1
    assert result["unchanged"] == 3
    rows = {r["equipment"]: r for r in graph.get_topology()}
    assert len(rows) == 4
    assert rows["RawWater_P03"]["area_id"] == "intake"
    assert rows["RawWater_P03"]["type_id"] == "centrifugal_pump"
    tag = _tag(graph, "RawWater_P03", "centrifugal_pump::discharge_pressure")
    assert tag == [f"{ROOT}/RawWater_P03/DischargePressure"]


def test_a_new_unit_names_the_area_and_type_it_could_not_link(graph, plant):
    new = _unit("RawWater_P03", "annex", ladybug_type_id="mystery")
    result = _commit(graph, plant + [new])
    text = "\n".join(result["problems"])
    assert "RawWater_P03" in text and "annex" in text and "mystery" in text
    assert "annex" not in {r["area_id"] for r in graph.get_topology()}


def test_a_unit_it_has_never_seen_the_tags_of_is_matched_by_name(graph, plant):
    plant[0]["instance_id"] = "Raw Water Pump 1"
    for name, info in plant[0]["attributes"].items():
        info["tag"] = f"Moved/P01/{name}"
    result = _commit(graph, plant)
    assert _by_unit(result)["Raw Water Pump 1"]["equipment_id"] == "raw_water_pump_1"
    assert result["updated"] == 1
    assert len(graph.get_topology()) == 3


# ── Never guess ───────────────────────────────────────────────────────────


def _fails_alone(graph, instances, *names):
    before = _everything(graph)
    result = _commit(graph, instances)
    assert _everything(graph) == before
    assert {
        u["instance_id"] for u in result["units"] if u["result"] == "failed"
    } == set(names)
    assert result["errors"] == result["failed"] == len(names)
    assert result["seeded_count"] == len(instances) - len(names)
    for name in names:
        assert any(name in p for p in result["problems"])


def test_tags_that_lead_to_two_units_fail_that_unit(graph, plant):
    stray = f"{ROOT}/HighService_P01/Vibration"
    plant[0]["attributes"]["Vibration"]["tag"] = stray
    _fails_alone(graph, plant, "RawWater_P01")


def test_a_name_two_units_share_fails_that_unit(graph, plant):
    for unit in ("raw_water_pump_1", "raw_water_pump_2"):
        graph.execute_write(
            "MATCH (e:Equipment {id: $id}) SET e.name = 'Twin'", {"id": unit}
        )
    twin = _unit("Twin")
    _fails_alone(graph, plant + [twin], "Twin")


def test_two_discovered_units_for_one_in_the_graph_both_fail(graph, plant):
    again = copy.deepcopy(plant[0])
    again["instance_id"] = "Alias"
    _fails_alone(graph, plant + [again], "RawWater_P01", "Alias")


def test_another_facility_is_refused(graph, plant):
    before = _everything(graph)
    result = _commit(graph, plant + [_unit("RawWater_P03")], facility="WTP_001")
    assert _everything(graph) == before
    assert result["seeded_count"] == 0
    assert result["errors"] == 4
    (problem,) = result["problems"]
    assert "WTP_001" in problem and FACILITY in problem


# ── Preview, errors and other writers ─────────────────────────────────────


def test_a_dry_run_gives_the_real_result_and_writes_nothing(graph, plant):
    plant[0]["attributes"]["Vibration"]["tag"] = "New/P01/Vibration"
    plant.append(_unit("RawWater_P03"))
    before = _everything(graph)
    preview = _commit(graph, plant, dry_run=True)
    assert _everything(graph) == before
    assert preview["added"] == preview["updated"] == 1
    assert _commit(graph, plant) == preview


def test_a_database_error_partway_leaves_the_graph_as_it_was(graph, plant, monkeypatch):
    from fieldworks.memory import commit

    real = commit.plan_commit

    def ends_badly(*args, **kwargs):
        plan = real(*args, **kwargs)
        plan.writes.append(("CREATE (:NoSuchTable {id: 'x'})", {}))
        return plan

    monkeypatch.setattr(commit, "plan_commit", ends_badly)
    before = _everything(graph)
    with pytest.raises(RuntimeError, match="[Nn]othing was saved"):
        _commit(graph, plant + [_unit("RawWater_P03")])
    assert _everything(graph) == before
    # And the graph still takes writes.
    monkeypatch.setattr(commit, "plan_commit", real)
    assert _commit(graph, plant + [_unit("RawWater_P03")])["added"] == 1


def test_an_incident_recorded_during_a_commit_is_kept(graph, plant, monkeypatch):
    from fieldworks.memory import commit

    real = commit.apply_commit
    writers = []

    def with_a_writer(*args, **kwargs):
        writer = threading.Thread(
            target=graph.record_incident,
            args=("s", "raw_water_pump_1", "worn", 0.8, "fault_detected"),
        )
        writer.start()
        writers.append(writer)
        writer.join(0.3)
        assert writer.is_alive()  # waiting for the commit
        return real(*args, **kwargs)

    monkeypatch.setattr(commit, "apply_commit", with_a_writer)
    _commit(graph, plant + [_unit("RawWater_P03")])
    writers[0].join(5)
    assert len(graph.get_equipment_history("raw_water_pump_1")["incidents"]) == 1


# ── An empty graph ────────────────────────────────────────────────────────


def test_an_empty_graph_gets_the_whole_plant(graph_client, plant):
    result = _commit(graph_client, plant)
    assert result["added"] == 3
    rows = {r["equipment"]: r for r in graph_client.get_topology()}
    assert set(rows) == {"RawWater_P01", "RawWater_P02", "HighService_P01"}
    assert rows["HighService_P01"]["area"] == "Distribution"
    assert rows["HighService_P01"]["type_name"] == "Pump"
    # The type is only a name so far, and the result says so once.
    (problem,) = result["problems"]
    assert "centrifugal_pump" in problem

    before = _everything(graph_client)
    assert _commit(graph_client, plant)["unchanged"] == 3
    assert _everything(graph_client) == before


def test_a_malformed_instance_fails_alone(graph, plant):
    result = _commit(graph, plant + [{"attributes": {}}, "not an instance"])
    assert result["seeded_count"] == 3
    assert result["errors"] == 2


# ── Attribute names ───────────────────────────────────────────────────────


def _define(graph, *names):
    """Give the pump type more attributes, each bound on raw_water_pump_1."""
    for name in names:
        p = {"id": f"centrifugal_pump::{name}", "name": name, "tag": f"old/{name}"}
        for q in (
            "CREATE (:Attribute {id: $id, name: $name})",
            "CREATE (:TagBinding {id: $id, tag_id: $tag, confidence: 'verified', notes: ''})",
            "MATCH (t:EquipmentType {id: 'centrifugal_pump'}), (a:Attribute {id: $id})"
            " CREATE (t)-[:DEFINES_ATTRIBUTE]->(a)",
            "MATCH (e:Equipment {id: 'raw_water_pump_1'}), (b:TagBinding {id: $id})"
            " CREATE (e)-[:BINDS_ATTRIBUTE {attribute_id: $id}]->(b)",
            "MATCH (b:TagBinding {id: $id}), (a:Attribute {id: $id})"
            " CREATE (b)-[:BINDING_OF]->(a)",
        ):
            graph.execute_write(q, {k: v for k, v in p.items() if f"${k}" in q})


@pytest.mark.parametrize(
    "one, other",
    [("温度", "圧力"), ("圧力", "温度"), ("Level 1", "Level1"), ("Level1", "Level 1")],
)
def test_names_that_look_alike_stay_apart(graph, plant, one, other):
    _define(graph, one, other)
    plant[0]["attributes"][one] = {"tag": "new/tag"}
    _commit(graph, plant)
    assert _tag(graph, "raw_water_pump_1", f"centrifugal_pump::{one}") == ["new/tag"]
    kept = _tag(graph, "raw_water_pump_1", f"centrifugal_pump::{other}")
    assert kept == [f"old/{other}"]


def test_a_name_that_could_be_two_attributes_is_not_guessed(graph, plant):
    _define(graph, "Level 1", "Level1")
    plant[0]["attributes"]["level_1"] = {"tag": "new/tag"}
    result = _commit(graph, plant)
    for name in ("Level 1", "Level1"):
        tag = _tag(graph, "raw_water_pump_1", f"centrifugal_pump::{name}")
        assert tag == [f"old/{name}"]
    assert any("level_1" in p for p in result["problems"])


def test_two_tags_for_one_attribute_are_not_guessed(graph, plant):
    """The known tag stays; the second one is reported."""
    plant[0]["attributes"]["vibration"] = {"tag": "second/vibration"}
    before = _everything(graph)
    result = _commit(graph, plant)
    assert _everything(graph) == before
    (problem,) = result["problems"]
    assert "second/vibration" in problem


def test_saving_nothing_leaves_an_empty_graph_empty(graph_client, plant):
    before = _everything(graph_client)
    assert _commit(graph_client, [{"attributes": {}}])["errors"] == 1
    assert _everything(graph_client) == before
    assert _commit(graph_client, plant)["added"] == 3
    assert len(graph_client.get_topology()) == 3


def test_a_tag_on_another_attribute_is_reported_and_left(graph, plant):
    attributes = plant[0]["attributes"]
    attributes["Vibration"], attributes["MotorCurrent"] = (
        attributes["MotorCurrent"],
        attributes["Vibration"],
    )
    before = _everything(graph)
    result = _commit(graph, plant)
    assert _everything(graph) == before
    assert len(result["problems"]) == 2
    assert all("RawWater_P01/" in p and "kept" in p for p in result["problems"])


def test_a_retyped_unit_keeps_attributes_discovery_names_differently(graph, plant):
    """Topics say BearingTemp; both types say "Bearing Temperature"."""
    _add_type(graph)
    for q in (
        "CREATE (:Attribute {id: 'booster::bearing_temp', name: 'Bearing Temperature'})",
        "MATCH (t:EquipmentType {id: 'booster'}), (a:Attribute {id: 'booster::bearing_temp'})"
        " CREATE (t)-[:DEFINES_ATTRIBUTE]->(a)",
    ):
        graph.execute_write(q)
    plant[0].update(ladybug_type_id="booster", type_confirmed=True)
    _commit(graph, plant)
    tag = _tag(graph, "raw_water_pump_1", "booster::bearing_temp")
    assert tag == [f"{ROOT}/RawWater_P01/BearingTemp"]
