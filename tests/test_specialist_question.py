"""What a Specialist is asked (#70): the operator's question, and its part of it."""

import pytest

from fieldworks.agents import specialist_question

QUESTION = "Please diagnose HighService_P01."


def test_the_question_comes_first_and_unchanged(wtp_topology):
    area = wtp_topology.process_areas[0]
    asked = specialist_question(QUESTION, area.id, wtp_topology)
    assert asked.startswith(QUESTION + "\n\n")


def test_the_note_names_the_area_and_all_its_units_and_no_other(wtp_topology):
    for area in wtp_topology.process_areas:
        note = specialist_question("How is it?", area.id, wtp_topology)
        assert area.name in note
        for unit in wtp_topology.equipment_instances:
            assert (unit.name in note) == (unit.process_area_id == area.id)


def test_a_cause_elsewhere_does_not_make_an_abnormal_reading_normal(wtp_topology):
    area = wtp_topology.process_areas[0]
    asked = specialist_question(QUESTION, area.id, wtp_topology)
    assert asked.replace("\n", " ").endswith(
        "A reading outside its normal range is not Normal, even if the cause is"
        " elsewhere."
    )


def test_an_area_without_units_gets_the_bare_question(wtp_topology):
    area = wtp_topology.process_areas[0]
    wtp_topology = wtp_topology.model_copy(
        update={
            "equipment_instances": [
                u
                for u in wtp_topology.equipment_instances
                if u.process_area_id != area.id
            ]
        }
    )
    assert specialist_question(QUESTION, area.id, wtp_topology) == QUESTION


def test_an_unknown_area_raises(wtp_topology):
    with pytest.raises(KeyError):
        specialist_question(QUESTION, "nowhere", wtp_topology)
