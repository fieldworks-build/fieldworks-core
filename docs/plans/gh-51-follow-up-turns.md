# Plan: Let follow-up turns answer without a verdict block

Issue: #51 · Status: done · Accepted: 2026-12-25

## Intent
A conversational follow-up gets a full re-diagnosis because the prompts ask for a verdict
block on every turn. Give hosts an instruction for follow-up turns, and state the rule in
the spec.

## What the code does today
- `SUMMARY_INSTRUCTION` already says to omit the block for a conversational follow-up, and
  the spec says a follow-up that isn't a fresh overview carries no SUMMARY.
- `FINDINGS_INSTRUCTION` has no such exception: "End your response with this block exactly".
  The spec says a Specialist without FINDINGS "has not finished" and the host must retry.
- waterworks-ai's single-agent prompt embeds both, so FINDINGS applies to every turn.

## Decisions (the issue's open question)
- A follow-up turn answers the question asked. It carries a block only when what it found
  **changes the status** last reported, or the operator asks for a new diagnosis or overview.
  This keeps the host's status current.
- A follow-up turn without a block is not a missing verdict: the host doesn't retry, and the
  last reported status stands.

## Files that change
- `fieldworks/agents/verdict.py`: new `FOLLOW_UP_INSTRUCTION`, stating the rule above and
  that it takes precedence over the output format instructions before it. The host adds it
  on follow-up turns, after the rest of its system prompt.
- `fieldworks/agents/__init__.py`: export it.
- `tests/test_verdict.py`: see Proof.
- `README.md`: when a host adds it.
- `pyproject.toml`: 1.9.0.

## Other repos
Filed 2026-12-25 as fieldworks-spec#30 and waterworks-ai#120.
- **fieldworks-spec**, "Say when a follow-up turn carries a verdict block": Part III, Verdict
  Blocks. Add the two decisions above, limit "A missing verdict" to diagnosis turns, and
  release as a minor version. Merges before the core PR.
- **waterworks-ai**, "Answer follow-ups without a re-diagnosis (core 1.9.0)": bump the pins
  and add the instruction on follow-up turns in `claude_loop.py` and `_run_cascade_only()`.
  Send it as a second system block, after the cached one, so the cached prefix still
  matches. Also fix `_run_cascade_only()`, which records every follow-up in the session
  summary as `status="Normal"`, even in the middle of a fault.

## Order of work
1. File the two issues and link them to #51.
2. Spec content PR.
3. The constant, its export and tests here. `scripts/verify.sh`.
4. Release 1.9.0, then the waterworks-ai change.

## Risks
- **A real status change goes unreported** because the model omits the block. The
  instruction names that case first. The live check covers it.
- **First-turn diagnoses start skipping the block.** `FINDINGS_INSTRUCTION` and
  `SUMMARY_INSTRUCTION` don't change; only a host that adds the new text sees new behavior.
- **Prompt wording can't be proven by unit tests.** Proof includes live runs in waterworks-ai.

## Rejected alternatives
- **A `follow_up=` flag on the builders**: waterworks-ai appends its own guidance after the
  builder's text and builds the single-agent prompt itself, so a flag would miss one path
  and sit mid-prompt in the other.
- **An exception inside `FINDINGS_INSTRUCTION`**: fan-out Specialists always need the block,
  and an exception gives them a reason to skip it.
- **A block on every turn, by spec**: contradicts the existing SUMMARY rule and leaves the
  problem in place.

## Proof
- Tests: `FOLLOW_UP_INSTRUCTION` is exported, names both cases that carry a block, and
  contains no block that `parse()` accepts. The existing instruction tests pass unchanged.
- `scripts/verify.sh` ends with `VERIFY OK`.
- In waterworks-ai, live: after a diagnosis, "is flow still dropping?" gets a short answer
  with no `verdict` event. After injecting a fault, the same question returns a block with
  the new status.

## Changes during build
- Added a live check before release, so wording problems don't need a second release: waterworks-ai's single-agent prompt, `claude-sonnet-5-5`, a simulated `mqtt__scan`, an earlier "Anomaly Detected" diagnosis, 4 runs per case. With the instruction, 20 of 20 runs were right: no block for an unchanged status or a general question; a block for recovered, worse, and "run a new diagnosis".
- The same check without the instruction didn't reproduce the reported re-diagnosis: this model already skips the block on simple follow-ups. It also skipped the block in 7 of 8 runs where the status had changed, which leaves the host's status out of date. The instruction fixes that case.
- The end-to-end check in waterworks-ai (last Proof item) belongs to waterworks-ai#120, which needs 1.9.0 on PyPI.
