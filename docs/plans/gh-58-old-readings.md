# Plan: Tell Specialists and Cascade how to treat old readings

Issue: #58 · Status: done · Accepted: 2026-12-25

## Intent
Core's prompts say nothing about old readings, so every host can diagnose a dead sensor from its
last value. Put the rule from the spec (Part III, Old readings, fieldworks-spec#33) in the prompts,
and give hosts the notes that made it work on small models in waterworks-ai#128.

## What reading the code found
- **The topology already links readings to units.** Each instance's `tag_bindings` hold full tag
  IDs, the same IDs a scan entry or `read_tag` result carries. Core can match them without knowing
  a plant's topic layout. waterworks-ai splits the topic path instead, which core can't do.
- **Matching on bindings also drops leftover topics.** waterworks-ai needed a special case for an
  old topic that shared a unit's name. A topic that no binding names is simply ignored.
- **waterworks-ai's rule is written in terms of `retain`**, which only mqtt-mcp has. Adapters
  1.1.0 report `stale`, so core's wording uses that and works for any protocol.
- **waterworks-ai installs `fieldworks-core>=1.9.0`**, so a fresh install gets this release before
  its own text is removed. Its Specialists would then see both rules.

## Decisions (the issue's open questions)
- **Core reads the results.** `LiveSignals(topology)` takes the results a Specialist's calls
  returned and works out which signals are live. The host decides which results to pass.
- **The rule goes into `build_specialist_prompt()` for everyone.** The spec requires it of every
  Specialist. `FOLLOW_UP_INSTRUCTION` is separate because it applies to some turns only.
- **The FINDINGS fallback stays in the host.** It is a model call. The host adds the same note to
  it, and the README says so.

## Files that change
- `fieldworks/agents/readings.py` (new)
  - `OLD_READINGS_INSTRUCTION`: the spec's three cases, `bad`, what counts as live, a unit with
    no live reading, and a unit with some.
  - `STOPPED_DATA_INSTRUCTION`: if the newest stored point for a signal is old, its data stopped
    then, and earlier points show the past. Included in the text above. Exported because a host
    writes its own Historian prompt.
  - `LiveSignals(topology)`:
    - `see(result)`: a tool result as a dict or JSON text. Uses scan or browse `entries` that
      carry a quality, or a single reading. Matches the ID against the bindings. Ignores history,
      trees, errors and anything it can't read.
    - A reading is live if its quality is good, or uncertain with `stale: false`. `stale: true` is
      never live. A signal seen live once stays live, because a short scan can miss a publish.
    - `silent_units()`: units with readings, none of them live.
    - `specialist_note(area_id)`: names each silent unit and each old signal of a live unit, with
      the status rule. Empty when everything seen was live.
    - `orchestrator_note()`: names the silent units, and says a fault reported there is history.
      Empty when there are none.
- `fieldworks/agents/specialist.py`: `build_specialist_prompt()` includes the instruction before
  the FINDINGS format. `build_orchestrator_system()` gains the spec's Cascade rule.
- `fieldworks/agents/__init__.py`: exports.
- `fieldworks/adapters/conformance.py`: a `stale` that isn't a boolean, or is `true` with quality
  `good`, is a problem in a reading or scan entry. An absent field passes.
- `tests/test_readings.py` (new), `tests/test_specialist.py`, `tests/test_conformance.py`.
- `README.md`: how a host uses `LiveSignals`, and where each note goes. `pyproject.toml`: 1.10.0.

## Other repos
- fieldworks-spec: the text is merged (#33). The v0.8 release names this version.
- fieldworks-adapters: done, 1.1.0 reports `stale`. With older adapters an uncertain reading has
  no `stale`, so it counts as not live.
- waterworks-ai: new issue after this release, drafted for approval. Move to core 1.10.0 and
  adapters 1.1.0, and delete `READING_QUALITY`, `DATA_STOPPED` and `_OldReadings`. Its
  running-state panel, retry call and saved session status stay.
- fieldworks-examples: none. Example 04 prints the prompt, so its output gets longer.

## Order of work
1. `LiveSignals` and its tests. `scripts/verify.sh` after each step.
2. The instructions and the two prompt builders.
3. The conformance check.
4. Model runs (see Proof). Adjust the wording until they pass, then README and version.
5. Review against `REVIEW.md`, then a draft PR with `Closes #58`.

## Risks
- **The new wording works less well than the wording already tested.** It changes `retain` to
  `stale` and drops InfluxDB. Unit tests can't show this, so the model runs repeat every
  waterworks-ai#128 case.
- **A fresh waterworks-ai install sees both rules.** They differ in one case: its
  text calls every `uncertain` `read_tag` result old, and core's calls one with `stale: false`
  live. The model runs include both rules together, and the waterworks-ai change follows soon after.
- **Every host's Specialist prompt grows**, by about 550 tokens. It is static, so it stays cached.
- **A bound signal that no result mentions isn't named in the note.** Core can't tell "silent"
  from "not asked for". The prompt rule still covers it.
- **An ID that doesn't match its binding gives no note**, for example when a host rewrites tag
  IDs. The prompt rule still applies, and the README says the IDs must match.

## Rejected alternatives
- **The host passes lists of live and old signals**: every host would repeat the live test and the
  matching, which is where waterworks-ai's bugs were.
- **Only the prompt rule**: Haiku Specialists didn't follow it reliably without the note.
- **Only the notes**: a host that doesn't use them would have no rule.
- **Move the FINDINGS fallback here**: core has no model client, by design.
- **Read `retain` as well**: it is MQTT's field, and adapters 1.1.0 always send `stale`.

## Proof
- `scripts/verify.sh` ends with `VERIFY OK`.
- Unit tests: each row of the spec's table; a silent, partly silent and live unit; a signal seen
  live once; an unbound topic; a scan that can't be read; history and trees ignored; no note when
  all is live; both binding forms; the conformance check accepts no `stale` and rejects `good`
  with `true`.
- Model runs with core's text and notes in place of waterworks-ai's, from a scratch script that
  isn't committed. Haiku 4.5 as the Specialist, at least 5 runs each: healthy, faulty, silent with
  normal values, silent with fault values, one old signal, and live but `uncertain`. Then Cascade
  with a past fault on a silent unit, with and without a live fault elsewhere. All must give the
  spec's status, and silent units a confidence of 0.3 or lower.
- The silent cases and the live but `uncertain` case again, with both rules in the prompt.
- `fieldworks test-adapter` passes against mqtt-mcp 1.1.0.

## Changes during build
- The rule is about 550 tokens, not the 300 first estimated here (Risks is corrected).
- **Model runs: 55 of 55 passed on the first wording.** Haiku 4.5 as the Specialist, 5 runs per
  case, with core's text and notes and no running-state hint. Healthy: Normal. Faulty: Fault
  Detected. Silent, with normal or fault values: Anomaly Detected at 0.3, and the first
  observation says there is no live reading. Live but `uncertain`: Fault Detected at 0.75 to 0.95,
  and called doubtful. One old signal: named, and judged on the rest. Cascade took a past fault on
  a silent unit as history, and still reported a live fault elsewhere. The silent and doubtful
  cases also passed with waterworks-ai's rule beside core's.
