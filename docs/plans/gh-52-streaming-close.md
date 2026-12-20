# Plan: A streamed block closes only on text that proves it closed

Issue: #52 · Status: done · Accepted: 2026-12-20

## Intent
`parse(text, final=False)` reports a FINDINGS or SUMMARY block before its bullet list has streamed. After the fix, a block counts mid-stream only once a complete line after it closes it, and the end of the streamed text never closes a block. `final=True` results don't change.

## Reproduced on main (1.7.0)
| Text so far ends with | `parse(final=False)` returns | Should return |
|---|---|---|
| `Confidence: 0.7\n` | Anomaly Detected, 0 points | None |
| `Confidence: 0.7\n\n` (the allowed blank) | Anomaly Detected, 0 points | None |
| `Key observations:\n` | Anomaly Detected, 0 points | None |
| `Key observations:\n- a\n` | Anomaly Detected, `['a']` | None (more bullets may follow) |

The cause: `text[header.end():].split("\n")` ends with the line still being written, which is `''` when a chunk ends at a newline. `_parse_block` reads that `''` as a blank line and closes the block. The lookahead for the allowed blank line also reads a missing next line as `""` and closes.

## Files that change
- `fieldworks/agents/verdict.py`: in `_parse_block`, when `final` is False, drop the last element of `lines`. It's the line still being written, possibly empty, and can't close anything. A blank line with no complete line after it doesn't close the block either way. Then the block isn't complete yet and `parse` returns None for it. Update the `parse()` docstring's streaming sentence.
- `tests/test_verdict.py`: chunk-boundary tests (below).

## Other repos
- **fieldworks-spec:** Part III "Parsing" states the streaming rule as "a block counts only once a blank line follows it". The new rule reads "once a complete line after it closes it; the end of the streamed text never closes a block". Tracked in fieldworks-build/fieldworks-spec#25, shared with #53.
- **waterworks-ai:** `chat-ui/verdict.py`'s resend at `done` (waterworks-ai#112) stays as a safety net. Bumping the pin is smslavin/waterworks-ai#117.

## Order of work
1. Write the failing tests:
   - `test_stream_cut_never_closes_a_block`: cut a FINDINGS block and a SUMMARY block, each followed by `\n\nMore text`, at every newline boundary up to the end of their bullet lists: after each field line, after the allowed blank line, after `Key observations:`/`Key points:`, after each bullet. Also cut mid-line inside a bullet. Each `parse(cut, final=False)` returns None.
   - `test_stream_reports_the_block_once_a_line_closes_it`: once the text holds the closing blank line and the first character of the next line (`\n\nM`), `final=False` returns the complete block with every point.
   - `test_final_is_unchanged_at_every_cut`: at each of the same cuts, `parse(cut, final=True)` returns what 1.7.0 returns. The expected values are written out in the test, not computed by the parser.

   Run them and confirm the first fails for the reason above. Commit `Add failing test for #52`, then lock the tests.
2. Fix `_parse_block`. Run `scripts/verify.sh`.
3. Unlock.

## Risks
- **The verdict arrives a line later.** A block followed by a non-blank line (`- b\nSo the pump…`) is now reported only once that line ends with its newline, not on its first character. Hosts that parse every chunk see it one line later at worst. At the end of a response, `final=True` reports it as before.
- **`test_streaming_waits_for_the_block_to_close`** already covers `open_list + "\n\nMore"` with `final=False`. The fix still returns the block there: the blank line is complete and `More` follows it. It must keep passing unedited.
- **The SUMMARY `Overview`-only case** (`SUMMARY:\nStatus: Normal\nOverview: Quiet.\n\nRest`) closes on the blank line plus `Rest`. Covered by the cut tests.

## Rejected alternatives
- **Close on a partial line when it can't become part of the block** (for example `So th` can never be a bullet): it saves one line of latency, but a partial `-` or `Ke` is ambiguous, and the rule gets harder to state in the spec than "complete lines only".
- **Leave it to hosts** (resend at done, as waterworks-ai does): every host would need the same workaround, and the spec already promises that a half-written list is never reported.

## Proof
- `tests/test_verdict.py::test_stream_cut_never_closes_a_block` fails before the fix and passes after, unedited.
- `test_stream_reports_the_block_once_a_line_closes_it` and `test_final_is_unchanged_at_every_cut` pass.
- The 1.7.0 tests in `tests/test_verdict.py` pass unedited.
- `scripts/verify.sh` ends with `VERIFY OK`.

## Changes during build
- Added `test_stream_overview_only_summary_waits_for_the_line_after_the_blank`, committed with the failing tests: a SUMMARY with no list closes mid-stream only once the complete line after its blank line arrives, because that blank might be the one allowed before `Key points:`. The plan's Risks line about this case assumed `Rest` was a complete line.
- `test_stream_reports_the_block_once_a_line_closes_it` and `test_final_is_unchanged_at_every_cut` passed before the fix, as guards. Only the cut tests and the overview-only test failed first.
- Status `done`. `scripts/verify.sh`: 330 passed, `VERIFY OK`.
