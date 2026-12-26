# Plan: A specialist reports on its own area, and says which units are affected

Issue: #70 · Status: done · Accepted: 2026-12-26

## Intent
A specialist's status should describe the equipment it covers, whatever the question is about, and
a finding should say which units it is about. Then a host can record an incident on the right units.

## What testing found
Haiku in waterworks-ai's specialist loop, with controlled readings. Each run has at most one faulty
unit.

| Case | Right today | Prompt rule | Note beside the question |
|---|---|---|---|
| Asked about another area; own area healthy | 0 of 18 | 2 of 18 | 18 of 18 |
| Asked about another area; **own area faulty** | 2 of 12 | 8 of 12 | 12 of 12 |
| Asked about the whole plant; another area faulty | 12 of 12 | 12 of 12 | 12 of 12 |
| Asked about its own unit, faulty or healthy | 12 of 12 | 12 of 12 | 12 of 12 |

- **It is worse than the issue says.** Asked about another area, a specialist also misses faults in
  its own. It usually answers without reading its equipment.
- **A rule in the system prompt isn't enough.** `LiveSignals` taught the same: smaller models follow
  a short note next to the input better than a rule far from it.
- **The right status doesn't tell which unit.** With the note, the 18 fault answers named all 18
  faulty units, and 42 healthy ones too ("Clarifier_01 is within limits"). A host can't tell them
  apart in prose.
- **A line in the block can.** With `Affected units:` in FINDINGS, 30 of 30 fault answers listed
  exactly the faulty unit, and all 90 statuses were right. Five wrote `[UV_01]`, with the template's
  brackets. Two of 60 Normal answers listed every unit instead of `none`.

The spec already says the first part: "A Specialist's FINDINGS status is the status of the equipment
it covers" (Part III). The second part is new to it.

## Decisions
1. **`specialist_question(question, area_id, topology)`** returns the operator's question followed by
   the note: this question goes to every Specialist, yours is this area and these units, read their
   current values, your Status is about them only. The host sends it instead of the bare question.
2. **FINDINGS gets an optional line, `Affected units: none | [names]`**, after Confidence. Verdict
   gets `units: list[str] | None`: names as written, `[]` for "none", and `None` if the line is
   missing. A missing line doesn't make the block invalid.
3. **A Normal verdict has no affected units.** `parse()` returns `[]` for it, whatever it lists.
4. **`parse()` doesn't check names against the topology.** It has none. The host does that.
5. **The system prompt doesn't change otherwise.** Adding the rule to the note gained nothing.

## Files that change
- `fieldworks/agents/specialist.py`: `specialist_question()`
- `fieldworks/agents/verdict.py`: the line in `FINDINGS_BLOCK`, one sentence in
  `FINDINGS_INSTRUCTION`, `units` in `Verdict` and `parse()`
- `fieldworks/agents/__init__.py`: exports `specialist_question`
- `tests/test_verdict.py`, `tests/test_specialist_question.py` (new)
- `README.md`

## Other repos
- **fieldworks-spec** (fieldworks-build/fieldworks-spec#38): the `Affected units` line and its parsing rule, that a host tells
  each Specialist its part of a question, and that an Incident goes to the affected units. Part IV
  says "for the equipment that specialist covers", which gives healthy units a fault history.
- **waterworks-ai** (new issue, blocks v3.10.0): send `specialist_question()`, and record incidents
  on `units` instead of the units the text names (waterworks-ai#137).
- fieldworks-examples: none. The new line is optional.

## Order of work
1. Failing tests for `units` and for `specialist_question()`, committed and locked.
2. The code, then the README.
3. Repeat the table above on the real functions, 10 runs per case, plus the extra cases under Risks.
4. After the merge: core 1.13.0, then waterworks-ai.

## Risks
- **The answer drifts from the question.** A specialist told to report on its area could ignore a
  narrow question ("How old is UV_01's lamp?"). Checked with three such questions in step 3.
- **A fault that crosses areas.** If a dead intake pump lowers a downstream level, that area must
  still report it, from its own readings. Checked with one such case.
- **An older core reads a new block.** An unknown line ends the block for core before 1.13.0: the
  status and confidence survive, the bullets don't. Prompt and parser ship in the same package, so
  only a host that mixes versions sees this.
- **The Historian** covers no area, so it doesn't get the note. Its FINDINGS shows the new line.

## Rejected alternatives
- Ask only the specialists a question concerns: the spec allows it, but waterworks-ai asks all of
  them on purpose, and they would then miss a fault elsewhere.
- A fourth status, "Out of scope": every consumer of a verdict would have to learn it.
- Let the host search the text for unit names, as waterworks-ai#137 does: 42 healthy units in 18
  runs, as above.
- Per-unit status lines: more useful for a plant map, but a larger contract, and a longer block.

## Proof
- `tests/test_verdict.py`: one unit, several, bold, bracketed, `none`, a missing line, a Normal
  verdict that lists units, and a block cut off after the line while streaming.
- `tests/test_specialist_question.py`: the question comes first and unchanged; the note names every
  unit of the area and none of another.
- The repeated runs: at least 9 of 10 right in every case, and no healthy unit listed as affected in
  a fault answer.
- waterworks-ai's tests pass against this branch.
- `scripts/verify.sh` ends with `VERIFY OK`.

## Changes during build
- The template reads `Affected units: none | names, separated by commas`, without brackets, because
  models copied them. `parse()` still accepts brackets, bold and a remark in parentheses.
- A Normal verdict gets `[]` even when the line is missing. A SUMMARY gets `None`.
- An area without units gets the bare question.
- Repeated runs on the real functions, 15 cases, 10 runs each: status right in 150, affected units
  in 149. The miss came from waterworks-ai's own request for a missing block, which doesn't ask for
  the line. All 30 narrow questions were answered. The tank fault in another area was reported in
  10 of 10.
