# Plan: Status is always one of three, and points are top-level bullets only

Issue: #53 · Status: done · Accepted: 2026-12-20

## Intent
`parse()` accepted a FINDINGS block that held a model's whole answer: a free-text status ("Normal (recovered from an earlier fault episode)") and about 20 points made from flattened sub-bullets. After the fix, `status` is always one of `STATUSES`, with any qualifier kept in `status_note`, and `points` holds top-level bullets only. The templates' instructions also tell the model the block is a short closing summary.

## Reproduced on main (1.7.0)
The session-217 block (issue body) parses to:
- `status`: `"Normal (recovered from an earlier fault episode)"`
- `points`: `['**Now:**', 'Flow 258', 'Power 43', '**Earlier:**', 'Flow fell']`, with sub-bullets promoted and markdown kept.

## Files that change
- `fieldworks/agents/verdict.py`:
  - **`_status(raw) -> tuple[str, str | None] | None`.** Strip bold and whitespace. Match a status from `STATUSES` case-insensitively at the start of the value, followed by the end of the value or a non-word character. The rest, with surrounding brackets, dashes and punctuation stripped, is the note. An unrecognized value returns None, which makes the block not a verdict, as a missing status already does. So `"Normality"` doesn't match, `"anomaly detected."` matches with no note, and `"**Fault Detected** — pump tripped"` gives note `"pump tripped"`.
  - **`Verdict` gains `status_note: str | None`.** The key is always present, so hosts can read it without `.get`.
  - **Points.** The first bullet after `Key observations:` / `Key points:` sets the list's indent. A later line indented deeper, whether a bullet or wrapped text, belongs to the bullet above it. It stays inside `block`, so hosts still strip it from the text, but it isn't a point. A bullet at the list's indent or less is a point. An unindented non-bullet line closes the block, as before.
  - **`FINDINGS_INSTRUCTION`** adds, after the block: "The block is a short closing summary, not the analysis: write the analysis first. Status is exactly one of the three values, with nothing after it. Key observations are 3–5 one-line bullets, with no sub-bullets."
  - **`SUMMARY_INSTRUCTION`** adds the same rules for `Status` and `Key points`; the detail still goes after the block.
  - **The `Verdict.status` docstring** now says the status is always canonical.
- `tests/test_verdict.py`: the tests below. `test_unknown_status_is_kept_verbatim` becomes `test_unknown_status_is_not_a_verdict`; see Risks.
- `pyproject.toml`: version 1.8.0. It's a minor release: `status_note` is a new field, and a block with an unknown status no longer parses. Released together with #52.
- `README.md`: the verdict line, if it describes the status as passed through verbatim (checked during the build).

## Other repos
- **fieldworks-spec** (fieldworks-build/fieldworks-spec#25): Part III "Parsing" gets three rule changes:
  - a status may carry a qualifier after it, and any other value means the block is not a verdict;
  - a line indented under a bullet belongs to that bullet and isn't a point;
  - the streaming rule from #52.

  FINDINGS and SUMMARY also say the key observations are a few one-line bullets and the analysis lives outside the block. It's a spec content PR (`spec/verdict-parsing`); the version bump waits for the next spec release PR.
- **waterworks-ai** (smslavin/waterworks-ai#117): bump `fieldworks-core` to `>=1.8.0` in `chat-ui`, `enterprise/orchestrator`, `enterprise/diagnose_plant_mcp` and `enterprise/query_history_mcp`. Check `multi_agent_loop`'s `_ensure_findings`, which now also fires on a free-text status (see Risks). Then release. Showing `status_note` on the verdict card is an open question for that issue.
- **fieldworks-examples**: none. No example uses the parser (grep, 2026-12-20).

## Order of work
(After #52's fix, on the same branch.)
1. Write the failing tests:
   - `test_status_with_a_qualifier_keeps_the_status_and_the_note`, parametrized: `"Normal (recovered from an earlier fault episode)"`, `"Fault Detected — pump tripped"`, `"**Anomaly Detected**: vibration"`, and `"anomaly detected."` (no note).
   - `test_unknown_status_is_not_a_verdict`: `"Degraded"`, `"Normality"`, `"Unknown"` all give None.
   - `test_an_unknown_status_falls_back_to_an_earlier_block`: an earlier valid block wins, per the "last complete block" rule.
   - `test_nested_bullets_stay_in_the_block_but_are_not_points`: the session-217 block parses to the two top-level points, and `block` runs through its last nested line.
   - `test_wrapped_bullet_text_is_not_a_point`.
   - `test_instructions_ask_for_a_short_closing_block`: both instructions name the three-value status rule and the bullet rule.

   Run them and confirm each fails for the reason above. Commit `Add failing test for #53` (the rename of the verbatim test is in this commit, so it's visible), then lock the tests.
2. `_status`, `status_note` and the docstrings. Run `scripts/verify.sh`.
3. Nested points. Run `scripts/verify.sh`.
4. Instructions. Version 1.8.0. Run `scripts/verify.sh`.
5. Unlock. Link fieldworks-spec#25 and waterworks-ai#117 in the PR.

## Risks
- **An existing test changes on purpose.** `test_unknown_status_is_kept_verbatim` asserts the 1.7.0 behavior that #53 removes. It's replaced in the failing-test commit, before any code changes, so the diff shows the contract change and not a fix weakening a test. Outside that test, the 1.7.0 tests pass unedited.
- **Hosts that read an unknown status.** In 1.7.0 a block with `Status: Degraded` came back with `status: "Degraded"`, and hosts treated it as unknown through `is_known_status()`. Now `parse()` returns None. The spec already ranks "no valid verdict" as unknown, so an unknown status still never reads as Normal. One host-visible difference: waterworks-ai's `_ensure_findings` runs its cheap follow-up call when `parse()` returns None, so a free-text status now triggers it. That's arguably right, and the waterworks-ai issue checks it.
- **A qualifier that changes the meaning** ("Normal, but fault suspected") parses as Normal with the note. That's the issue's stated outcome. The note keeps the text so a host can show it, and the instruction change makes it rarer.
- **Prompt text changes** affect every host's model output, which is the point. waterworks-ai's prompt tests check that each block appears exactly once, not the exact wording.
- **Prompt caching**: the instruction text sits in the system prompt, so a host's cache misses once after the upgrade.

## Rejected alternatives
- **A cap on `points` in the parser** (the issue's open question): the parser would drop data silently, and a sensible cap depends on the host's display. The instruction asks for 3–5 points, and hosts cap what they show (waterworks-ai#112 shows 4 of more than 6).
- **Strip markdown from points**: hosts render it differently, and waterworks-ai now renders inline markdown. The parser keeps the text as written.
- **Keep an unknown status verbatim and add only `status_note`**: then `status` still isn't always one of `STATUSES`, which is the issue's first outcome, and every host keeps checking.

## Proof
- The six new tests fail before the fix and pass after, unedited.
- The 1.7.0 tests other than the replaced one pass unedited.
- `scripts/verify.sh` ends with `VERIFY OK`.
- `pyproject.toml` reads 1.8.0.

## Changes during build
- Wrapped text indented under a bullet joins that bullet's point, instead of being left out. It still never becomes a point of its own, which is what `test_wrapped_bullet_text_is_not_a_point` asserts. Text under a nested sub-bullet stays with the sub-bullet: in `block`, not in a point.
- The FINDINGS rules sit before the block, not after it. `test_specialist_prompt_ends_with_the_findings_instruction` (1.7.0, unedited) requires the specialist prompt to end with `FINDINGS_BLOCK` itself. Each rule is on its own line, so the instruction test's phrases don't break across lines.
- Not in the plan: `fieldworks/agents/enterprise.py`'s `format_plant_summary` appends `status_note` to the status line, with a new test in `tests/test_agents_enterprise.py`. In 1.7.0 the qualifier reached the enterprise orchestrator inside the verbatim status; without this, #53 would drop it from cross-plant answers.
- The README verdict example shows `status_note` and the top-level-points rule. `pyproject.toml` is at 1.8.0.
- `scripts/verify.sh`: 343 passed, `VERIFY OK`. The tests in `tests/test_verdict.py` are unchanged since `f3a1b8a`.
