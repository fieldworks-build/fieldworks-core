# Plan: Check the values in an adapter's tree

Issue: #60 · Status: done · Accepted: 2026-12-26

## Intent
The conformance suite fails an adapter whose tree returns a value without its quality or timestamp.
opcua-mcp did that until 1.1.1 and passed.

## What reading the code found
- **`_check_tree()` calls the tool with `{}`.** Values are off by default in both mqtt-mcp and
  opcua-mcp, so the suite has never seen one.
- **The existing checks can be reused.** A trial with `include_values: true` and `_vqt_problems()`:

  | Adapter | Readings in the tree | Faulty |
  |---|---|---|
  | opcua-mcp 1.1.0 | 14 | 14 (no `tag_id`, `quality`, `timestamp` or `units`) |
  | opcua-mcp 1.1.1 and 1.1.2 | 14 | 0 |
  | modbus-mcp | 0, it reads nothing live here | – |

  mqtt-mcp wasn't in the trial. Its code puts the same envelope as `read_tag` on each leaf.
- **One rule finds a reading in every shape:** an object with a `value` that isn't itself an object.
  An MQTT topic level named `value` is an object, so it isn't mistaken for one.

## Decisions (the issue's open questions)
- **One call, not two.** Ask for values if the tool has an `include_values` input. A second call to
  mqtt-mcp would add 10 s. The shape check runs on the same result.
- **A separate check,** "get_topic_tree/get_node_tree: values", so a report says which part failed.
- **Skip it when the tree has no readings.** Part I makes values optional, and modbus-mcp has none.
- **Check `error` lightly:** if a node has an `error` object, it needs a `code` and a `message`. Part I
  doesn't define errors inside a tree, but does define that shape for errors.
- **Report the first 5 problems** with their paths, as the scan check does.

## Files that change
- `fieldworks/adapters/conformance.py`: `CHECK_TREE_VALUES`, `_tree_readings()`, `_check_tree()`.
- `tests/fixtures/fake_adapter.py`: values when asked, and faulty ones in `malformed`.
- `tests/test_conformance.py`: the new check passing, failing and skipped.
- `README.md` if it lists the checks.

## Other repos
- **fieldworks-spec:** none required. Part II's list of checks could mention it. Optional, not filed.
- **fieldworks-adapters:** its CI installs the newest core and fails if any modbus-mcp check is skipped,
  which this one will be. That workflow must allow the skip before core is released.

## Order of work
1. Tests and fixture, then the check.
2. Run against mqtt-mcp 1.1.0, opcua-mcp 1.1.0 (must fail), 1.1.1 and 1.1.2, and modbus-mcp.
3. `scripts/verify.sh`, review against `REVIEW.md`.

## Risks
- **Third-party adapters may start failing.** They would be returning values without a quality, which
  Part I forbids. It belongs in the release notes.
- **A larger response** on a real plant, since values are included. opcua-mcp stops at 1000 nodes.
- **On a busy MQTT broker** the check covers whatever published in 10 s. None means a skip.

## Rejected alternatives
- **A second call with values:** keeps the default call tested, but costs mqtt-mcp 10 s. The default
  call differs only in leaving values out.
- **Fold it into the existing check:** a report couldn't tell a missing tree from a bad value.
- **Fail when there are no values:** would fail modbus-mcp, which follows the spec.

## Proof
- The new tests pass, and existing conformance tests pass unchanged.
- opcua-mcp 1.1.0 fails the new check. mqtt-mcp 1.1.0, opcua-mcp 1.1.1 and 1.1.2 pass it.
  modbus-mcp skips it.
- `scripts/verify.sh` ends with `VERIFY OK`.

## Changes during build
- **A node's `error` is only checked where there is a `node_id`.** An MQTT topic may end in `/error`,
  and its reading would have been taken for a node error.
- **The adapters CI does need a change** (see Other repos). The plan had said none.
- mqtt-mcp 1.1.0 was checked against a small Python broker, since Docker wasn't running. It passes.
