"""Old readings — what an agent may conclude from them (spec Part III, Old readings).

A reading is evidence about the present only if it is live. The prompt
builders embed OLD_READINGS_INSTRUCTION, which says so. Smaller models don't
follow it reliably on its own: waterworks-ai's Haiku specialists still
diagnosed faults from a dead sensor's last values (waterworks-ai gh-128). What
worked was a short note, next to the readings, naming the signals that aren't
live. LiveSignals writes that note, and one for Cascade, which sees no readings.

Pure text and logic, no model provider. The host runs the tools, passes their
results to LiveSignals.see(), and places the notes.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from fieldworks.topology.schema import TopologyConfig

STOPPED_DATA_INSTRUCTION = """Stored history holds only values that were recorded at the time. If the newest
stored point for a signal is more than a few minutes old, its data stopped then:
say when. The points before that show the past. They don't show or confirm the
present state."""
"""For an agent that reads history but no current values, such as the
Historian. OLD_READINGS_INSTRUCTION already contains it."""

OLD_READINGS_INSTRUCTION = f"""── Old readings: check this before you choose a Status ────────────────────────
A reading may carry "stale". It says whether the value is old, whatever its
timestamp says:
- "stale": true is an old value: the last one known, maybe from days ago. Report
  it as the last known value, never as the current one. It never decides a Status.
- Quality "uncertain" with "stale": false is live but doubtful. Use it, and say
  its quality is uncertain. It may show a fault in progress.
- Quality "uncertain" without "stale" may be old. Say so. It doesn't decide a
  Status alone.
Never use a reading whose quality is "bad". A reading is live if its quality is
"good", or "uncertain" with "stale": false.

{STOPPED_DATA_INSTRUCTION}

Before you choose a Status for a unit, sort its signals into live and not live:
- No signal is live: its present state is unknown and its data is missing.
  Status is Anomaly Detected and Confidence is 0.3 or lower, whatever the old
  values were. Healthy old values don't make it Normal. Old values that match a
  fault mode don't make it Fault Detected and don't raise Confidence: the fault
  may be long gone. The first observation says there is no live reading, and
  since when if stored history shows it. Give the last values as history only.
- Some signals are live: judge the unit on those alone. An old signal is
  missing evidence, not a symptom, so don't match it to a fault mode. Name it
  as having no live reading, and lower Confidence.
If you cover several units, a live fault on one still sets the overall Status
and Confidence. Still name any unit with no live reading."""


class LiveSignals:
    """Which of the plant's signals the tool results so far had a live reading for.

    Use one per question and share it between that question's Specialists:

        signals = LiveSignals(topology)
        signals.see(tool_result)            # each result a Specialist gets
        signals.specialist_note(area_id)    # "" when everything seen was live
        signals.orchestrator_note()         # for Cascade's synthesis

    Results are matched to units by the tag IDs in the topology's
    tag_bindings, so a reading of a tag that nothing binds is ignored.
    """

    def __init__(self, topology: TopologyConfig):
        self._topology = topology
        self._signals_of: dict[str, list[tuple[str, str]]] = {}
        # Unit id → attribute id → seen live. Only signals that were read.
        self._live: dict[str, dict[str, bool]] = {}
        for unit in topology.equipment_instances:
            for attribute_id, binding in unit.tag_bindings.items():
                self._signals_of.setdefault(binding.tag_id, []).append(
                    (unit.id, attribute_id)
                )

    def see(self, result: str | Mapping[str, Any]) -> None:
        """Take in a tool result, as the adapter returned it or as JSON text.

        Reads a scan or browse result's entries, or a single reading. Anything
        else says nothing about the present and is ignored: history, a topic
        tree, an error, text that isn't JSON.
        """
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                return
        if not isinstance(result, Mapping):
            return
        entries = result.get("entries", [result])
        if not isinstance(entries, list):
            return
        for entry in entries:
            if isinstance(entry, Mapping) and "quality" in entry:
                self._see_reading(entry)

    def _see_reading(self, reading: Mapping[str, Any]) -> None:
        # Part I leaves a scan entry's ID field to the protocol.
        tag_id = next(
            (reading[k] for k in ("tag_id", "topic", "node_id") if k in reading), None
        )
        if not isinstance(tag_id, str):
            return
        for unit_id, attribute_id in self._signals_of.get(tag_id, []):
            signals = self._live.setdefault(unit_id, {})
            # Live once is live: a short scan can miss a publish.
            signals[attribute_id] = signals.get(attribute_id, False) or _is_live(
                reading
            )

    def silent_units(self) -> list[str]:
        """IDs of the units that were read and had no live reading at all."""
        return [
            unit.id
            for unit in self._topology.equipment_instances
            if self._live.get(unit.id) and not any(self._live[unit.id].values())
        ]

    def specialist_note(self, area_id: str) -> str:
        """The note for the Specialist covering area_id; "" if none is needed.

        Put it right after the tool results, and in any call that asks the
        model for a missing FINDINGS block, since that call sees no readings.

        It ends by asking for the silent units in Affected units. Without that,
        a silent unit beside a live fault was left out, or the fault was rated
        down to Anomaly Detected (#73). The same rule in the system prompt
        helped less, and also listed units with a single old signal.
        """
        silent = self.silent_units()
        silent_here = []
        lines = []
        for unit in self._topology.instances_in_area(area_id):
            if unit.id in silent:
                silent_here.append(unit.name)
                lines.append(
                    f"- {unit.name}: no live reading at all. Its present state is "
                    "unknown. On its own it is Status: Anomaly Detected, "
                    "Confidence: 0.3. Not Fault Detected, even if its old values "
                    "or stored history match a fault mode, and not Normal."
                )
                continue
            names = {
                a.id: a.name
                for a in self._topology.get_equipment_type(unit.type_id).attributes
            }
            old = [
                names.get(attribute_id, attribute_id)
                for attribute_id, live in self._live.get(unit.id, {}).items()
                if not live
            ]
            if old:
                lines.append(
                    f"- {unit.name}: no live reading of {', '.join(old)}. Say so. "
                    "Choose the Status from its live signals alone: the old value "
                    "is not a symptom, however far out of range it is."
                )
        if not lines:
            return ""
        if silent_here:
            lines.append(
                f"Name {', '.join(silent_here)} in Affected units, whatever else "
                "you find. A live fault on another unit still makes your Status "
                "Fault Detected: then name that unit too."
            )
        return "Checked against your readings:\n" + "\n".join(lines)

    def orchestrator_note(self) -> str:
        """The note for Cascade's synthesis; "" when no unit is silent.

        Put it after the Specialists' findings.
        """
        silent = set(self.silent_units())
        if not silent:
            return ""
        names = [u.name for u in self._topology.equipment_instances if u.id in silent]
        return (
            "Checked against the live readings: no live reading at all from "
            f"{', '.join(names)}, so the present state there is unknown. A fault "
            "that any agent reports there, the Historian included, comes from "
            "data that has stopped: report it as history. For those units use "
            "Status: Anomaly Detected. Only a fault with live readings makes the "
            "Status Fault Detected."
        )


def _is_live(reading: Mapping[str, Any]) -> bool:
    """The spec's definition: good, or uncertain and known to be current."""
    if reading["quality"] == "good":
        return reading.get("stale") is not True
    return reading["quality"] == "uncertain" and reading.get("stale") is False
