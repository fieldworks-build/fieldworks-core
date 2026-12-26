# Plan: Commit a discovery without duplicating the plant

Issue: #65 · Status: done · Accepted: 2026-12-26

## Intent
Committing a discovered topology to a graph that already holds the plant adds a second copy of every
unit and reports success. Match discovered units to the ones already there, change only what
differs, and say exactly what changed.

## What reading the code found
- **Units are matched by ID only.** `seed_topology()` stores the ID `raw_water_pump_1` with the
  name `RawWater_01`. Discovery only knows `RawWater_01`.
- **Tags identify the unit.** For the waterworks simulator, all 33 discovered tags are bound in the
  seeded graph, and each of the 10 units' tags lead to exactly one unit.
- **A type that isn't in the graph is skipped silently.** The template's `centrifugal_pump` isn't
  in a graph that says `pump`, so four pumps get no type and their 16 bindings no attribute.
- **Transactions work, but not on the shared connection.** Another thread's incident joined the
  open transaction and was lost in the rollback. From a second connection, its write was refused
  at once: the database allows one write transaction at a time.
- **waterworks-ai's route is the only caller**, and nothing in its UI calls that route.

## Decisions (the issue's open questions)
- **Match by tag first, then by ID or name.** Tags decide if they lead to exactly one unit. With no
  known tag, one unit with that ID or name is the match. If the tags lead to two units, or two
  units share the name, that unit isn't saved and the result says why.
- **The graph's type wins, unless the operator corrected it.** The type sets a unit's normal ranges
  and alarm severities, and discovery only guesses it from a topic name. An instance with
  `type_confirmed: true` replaces it. Otherwise a different type is reported and left alone.
- **A discovered tag replaces the graph's**, because discovery saw it on the live system and the
  operator reviewed it. A tag that didn't change keeps its confidence and notes.
- **An empty graph gets the areas and types that discovery names.** The types have no attributes or
  fault modes, because discovery can't know them, and the result says so. In a graph that already
  has a facility, a missing area or type is reported and not created: there it means that the
  template and the topology use different names.
- **A different facility is refused.** The graph holds one facility per deployment. If
  `facility_id` isn't the one in the graph, nothing is written.

## Result
`seed_discovered_topology(facility_id, facility_name, instances, dry_run=False)` returns:
- `seeded_count`: units added, updated or unchanged. `errors`: units not saved. Both keep their
  names.
- `added`, `updated`, `unchanged`, `failed`: counts.
- `units`: for each instance, its `instance_id`, the graph's `equipment_id`, what happened, and
  `changes` such as "Flow: tag A -> B".
- `problems`: one line for each area, type, attribute or facility that couldn't be linked.

`dry_run=True` returns the same without writing. waterworks-ai#136 needs it to show the changes
before a commit.

## Files that change
- `fieldworks/memory/commit.py` (new): `plan_commit()` reads the graph and works out the result and
  the writes. `apply_commit()` runs the writes in one transaction on its own connection.
- `fieldworks/memory/graph.py`: `seed_discovered_topology()` calls those two. A write lock covers it,
  `execute_write()`, `record_incident()`, `record_observation()` and `link_incident_precedes()`.
- `fieldworks/topology_builder/inference.py`: the docstring lists `type_confirmed`.
- `tests/test_memory_commit.py` (new). `tests/test_topology_builder_discovery.py`: its end-to-end
  test also checks `get_topology()`.
- `README.md`: the result and `dry_run`. `pyproject.toml` stays; the release bumps it.

## Other repos
- waterworks-ai#136 uses the result, `dry_run`, `type_confirmed` and the real facility ID.
- fieldworks-spec: none. "Bulk-write a confirmed topology-builder result" stays true.

## Order of work
1. Failing tests, committed and locked.
2. The write lock.
3. `plan_commit()` and `apply_commit()`, then the switch in `graph.py`.
4. README. Then the same live discovery against a graph seeded from waterworks-ai's topology.yaml.

`scripts/verify.sh` after each step.

## Risks
- **A wrong match changes the wrong unit.** That is worse than a duplicate, because a binding's tag
  is also where a control write goes. So an unclear match is never guessed, tags must agree on one
  unit, and every change is listed.
- **A graph that already has duplicates** from an earlier commit makes every match unclear. Those
  units are refused and named. Cleaning them up isn't part of this.
- **The write lock could stall recording** while a commit runs. The matching happens inside the
  lock, so the graph can't change between the plan and the writes. A test records an incident
  during a commit and finds it afterward.
- **A database error partway** rolls everything back and raises, saying nothing was saved.

## Rejected alternatives
- Give discovered units the graph's IDs by a naming rule (`RawWater_01` to `raw_water_pump_1`):
  works for one plant's names only.
- Replace the whole static layer on each commit: it would drop everything topology.yaml knows that
  discovery doesn't, and unlink the incidents.
- Always take discovery's type: the pumps here would lose their ranges and fault modes.

## Proof
In `tests/test_memory_commit.py`, on a graph seeded from the waterworks fixture topology:
- A discovery of the same plant leaves the counts of units, bindings and facilities as they were,
  and every unit is `unchanged`. A second commit gives the same.
- A new tag replaces the old one on the same binding. A confirmed type replaces the old one; an
  unconfirmed one is reported and left.
- A new unit is added and appears in `get_topology()`.
- Tags that lead to two units, and a name shared by two, fail that unit and save the rest.
- Another facility's ID writes nothing.
- Incidents and observations on a unit are still there after its type and tag change.
- `dry_run` gives the result that the real commit then gives, and changes nothing.
- A database error partway leaves the graph as it was.
- An incident recorded during a commit is kept.
- In an empty graph, `get_topology()` returns every unit committed.

Live: the simulator's discovery against waterworks-ai's seeded graph adds nothing.
`scripts/verify.sh` ends with `VERIFY OK`.

## Changes during build
- **Attributes are matched by name, ignoring case and punctuation.** Topics say `DischargePressure`
  where a topology says "Discharge Pressure". An exact match wins, and a loose one counts only if
  there is just one.
- When a type is replaced, the unit's bindings move to the new type's attributes. A binding with no
  match there is reported.
- The graph's area stays too, for the same reason as its type. A different one is reported.
- Two tags for one attribute: the one the graph knows stays, and the other is reported.
- A known tag stays on the attribute the graph gives it. If discovery names another, that is
  reported.
- A commit that saves no unit writes nothing, so it can't leave a lone facility in an empty graph.
- The live check used the discovery recorded for waterworks-ai#132, not a new crawl.
