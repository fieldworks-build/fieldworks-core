# Plan: Link incidents to their unit, by ID or name

Issue: #67 · Status: done · Accepted: 2026-12-26

## Intent
An incident recorded against `RawWater_01` is never linked to the unit whose ID is
`raw_water_pump_1`, and nobody is told. Accept either, save the incident and its link together, and
fail when the unit isn't there.

## What reading the code found
- **No unit in either local waterworks-ai plant has a history.** None of the 1,886 and 1,013
  incidents is linked. Agents and the UI use names, and `seed_topology()` gives units separate IDs.
- **The node and the link are two statements.** When the second matches nothing, the first stays.
- **An observation fails the same way**, so an operator's saved insight reports success and is
  attached to nothing.
- **Two more links are skipped silently**: an incident's `fault_mode_id`, and both ends of
  `link_incident_precedes()`.
- **waterworks-ai is ready for an error.** An MCP tool that raises comes back as text starting with
  "Error". Its insight route already turns that into a failed save, and its client logs it.
- **`MemoryClient.get_context()` reads history while building a prompt.** The spec says that a
  memory failure must not stop a session.

## Decisions (the issue's open questions)
- **An unknown unit raises** `UnknownUnitError`, a `LookupError`, and nothing is saved. So does a
  name that two units share, and the message lists their IDs.
- **An ID wins over a name**, so a caller that passes the ID gets what it gets today.
- **`get_equipment_history()` raises too.** An empty history reads as "nothing ever happened to this
  unit", which is what misled the agents. For a known unit the result adds `equipment_name`, and
  `equipment_id` is the graph's ID.
- **An unknown fault mode or incident raises as well**, for the same reason.
- **`get_context()` skips an unknown unit** and logs a warning, so a prompt is still built.
- **No report of unlinked incidents.** They can't be created any more.

## Files that change
- `fieldworks/memory/graph.py`: `UnknownUnitError`. `_unit_id()` turns an ID or name into the ID.
  `record_incident()`, `record_observation()` and `link_incident_precedes()` check what they link to,
  then save the node with its links in one statement. `get_equipment_history()` uses `_unit_id()`.
- `fieldworks/memory/client.py`: `get_context()` as above.
- `fieldworks/memory/__init__.py`: exports `UnknownUnitError`.
- `tests/test_memory_graph.py`, `tests/test_memory_client.py`: the tests below, on a graph filled by
  `seed_topology()`.
- `README.md`: one line on IDs, names and the error.

## Other repos
- waterworks-ai, a new issue: take the core release in memory-mcp, log what a failed
  `record_incident` says, and link the existing incidents in both plants.
- fieldworks-spec: none. It already says that an incident is linked to its equipment.

## Order of work
1. Failing tests, committed and locked.
2. `_unit_id()` and the write methods.
3. `get_equipment_history()` and `get_context()`.
4. README.

`scripts/verify.sh` after each step.

## Risks
- **A host that records against unknown units starts getting errors.** That is the purpose, and the
  release notes say so. waterworks-ai handles them already.
- **Agents start seeing history they never had.** Diagnoses may change once past incidents appear.
  It happens when waterworks-ai upgrades, so its issue includes a live diagnosis.
- **A name could match the wrong unit** if two share it. That raises instead of choosing.

## Rejected alternatives
- Have waterworks-ai send IDs: every host would need the same fix, and agents would still ask for
  history by the name they see.
- Make the unit's name its ID in `seed_topology()`: changes every existing graph, and a name isn't
  unique.
- Save the incident unlinked and return a warning: keeps the text, but no one can find it by unit.

## Proof
On a graph filled by `seed_topology()`:
- An incident and an observation recorded by name appear in the history asked for by name and by ID.
- An unknown unit and a shared name raise, and the number of incidents and observations is
  unchanged. The same for an unknown fault mode, and for an unknown incident in
  `link_incident_precedes()`.
- An ID that is also another unit's name goes to the unit with that ID.
- `get_context()` with one unknown unit still includes the others' incidents.
- `scripts/verify.sh` ends with `VERIFY OK`.

## Changes during build
- An unknown fault mode or incident raises a plain `LookupError`. `UnknownUnitError` is one too, so
  a caller can catch both.
