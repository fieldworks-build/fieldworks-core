# Plan: List silent units, and units affected from elsewhere, in Affected units

Issue: #73 · Status: done · Accepted: 2026-12-28

## Intent
Spec v0.9 counts every unit that isn't Normal as affected, including one with no live reading and one
whose abnormal readings have a cause elsewhere. Core's prompt text doesn't say so. Make Specialists
list both, without changing what already works.

## What testing found
Haiku 4.5 with core 1.13.0's prompt, question note and readings note, on waterworks-ai's topology with
made-up readings. "Right" means the status and the exact list of units.

| Case | Right today | With the fix |
|---|---|---|
| Silent unit alone, or a whole area silent | 30 of 30 | not rerun |
| Silent unit beside a live fault, Intake pumps | **0 of 10** | 10 of 10 |
| Silent unit beside a live fault, three other cases | 29 of 30 | 10 of 10 (one case) |
| Own readings abnormal, cause in another area | **7 of 10** | 20 of 20 |
| Own readings abnormal, cause in the same area | 19 of 20 | 10 of 10 (one case) |
| Cause in another area, own units healthy | 20 of 20 | 20 of 20 |
| All healthy | 10 of 10 | 10 of 10 |
| One old signal, everything else normal | 10 of 10 | not rerun |
| One old signal beside a live fault on another unit | 9 of 10 | 15 of 20 |

- **A silent unit can hide a live fault.** This is worse than the issue says. In the Intake case, 5 of 10
  left the silent pump out. The other 5 listed both, but called the area `Anomaly Detected` although
  they described the live fault. The readings note says a silent unit "on its own" is
  `Anomaly Detected`, and says nothing about the rest of the area.
- **"Whatever happens elsewhere" is read too widely.** The question note ends with "Normal if their own
  readings are normal, whatever happens elsewhere". Two of 10 called a tank at 9% (normal: 20 to 90)
  `Normal`, because the cause was upstream.
- **Changing the system prompt does harm.** The spec's definition in `FINDINGS_INSTRUCTION` didn't fix
  either gap, and made 20 of 20 list a unit that only had one old signal.
- **One old signal beside a live fault** is sometimes listed wrongly, already without the fix. 9 of 10
  against 15 of 20 is too few runs to say whether the fix makes it worse. A clause in that unit's
  note gave 17 of 20, which is no clear gain.

## Decisions
1. **`LiveSignals.specialist_note()` ends with a line when a unit is silent**: "Name {units} in
   Affected units, whatever else you find. A live fault on another unit still makes your Status Fault
   Detected: then name both."
2. **`specialist_question()` ends with**: "A reading outside its normal range is not Normal, even if
   the cause is elsewhere."
3. **`FINDINGS_INSTRUCTION` stays as it is**, although "or only feel its effects" doesn't match the
   spec. The build tests removing only those five words. They go if no case gets worse, and otherwise
   they stay, with the reason in a comment.
4. **The old-signal case isn't fixed here**, as long as the build shows that the fix doesn't make it
   worse. It exists today, and its cost is smaller: the unit did lose a signal, and the status is
   right. The issue's third outcome is met only when nothing else
   is wrong; the PR says so.

## Files that change
- `fieldworks/agents/readings.py`: decision 1, and the docstring
- `fieldworks/agents/specialist.py`: decision 2, and the docstring
- `fieldworks/agents/verdict.py`: decision 3, only if the test allows it
- `tests/test_readings.py`, `tests/test_specialist_question.py`
- `pyproject.toml`: 1.13.1. No API changes.

## Other repos
- waterworks-ai: no code change. chat-ui already sends both notes, also in its request for a missing
  FINDINGS block. It gets the fix with a dependency upgrade.
- fieldworks-spec: at its next release, drop this gap from the Compatibility row.
- fieldworks-examples: none.
- Found on the way, needs its own issue here (to draft): `parse()` refuses a block whose header is a
  markdown heading (`## FINDINGS:`) or has a blank line after it. That happened in 4 of 471 answers.
  A host's retry covers it, at the cost of a second call.

## Order of work
1. Failing unit tests, committed and locked.
2. Decisions 1 and 2. `scripts/verify.sh` after each.
3. The model runs under Proof, then decision 3.
4. waterworks-ai's tests against this branch. Version. Draft PR with `Closes #73`.

## Risks
- **The new line makes a model list silent units and miss the fault.** It says to name both; the runs
  check the status and the list together.
- **Models follow a note differently.** Only Haiku 4.5 is tested, since the hosts' Specialists use it.
- **10 runs per case show large effects only.** A case counts as worse if it drops by 3 or more of 10,
  and is then rerun with 20.

## Rejected alternatives
- **Put the spec's definition in the system prompt**: tested, see above.
- **Let `parse()` or the host add silent units**: the host would overrule the finding, and the wrong
  status would stay.
- **Leave it, since a silent unit alone works**: a missed fault status is the costliest error here.

## Proof
- `tests/test_readings.py`: the line names each silent unit of the area and no other; there is none
  when only single signals are old.
- `tests/test_specialist_question.py`: the note has the new sentence; the question still comes first and
  unchanged; an area without units still gets the bare question.
- Model runs with the real functions, from a scratch script that isn't committed: all 18 cases, 10 runs
  each. At least 9 of 10 right in every case, except one old signal beside a live fault. That one gets
  30 runs with the fix and 30 without, and may be at most 3 lower. If it is lower than that, the plan
  comes back to the user before the PR.
- waterworks-ai's tests pass against this branch.
- `scripts/verify.sh` ends with `VERIFY OK`.

## Changes during build
- The readings note says "then name that unit too", not "then name both": more than one unit can be
  silent.
- **Model runs with the real functions: 9 or 10 of 10 right in all 17 cases with that limit.** The
  Intake case went from 0 to 10 of 10, and a cause in another area from 7 to 9. One old signal beside
  a live fault was right in 23 of 30, against 25 of 30 without the fix.
- **A small side effect.** A silent unit whose old values look like a fault, with no live fault
  anywhere, was called `Fault Detected` in 3 of 50 runs, against 0 of 30 without the fix. A clause
  saying that old values never do that gave 2 of 50, so it was left out.
- **Decision 3: the five words stay.** Without them, that same case was right in 25 of 30, and no case
  got better.
