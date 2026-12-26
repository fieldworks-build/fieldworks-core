# Plan: Crawl the whole OPC-UA server, and say what's missing

Issue: #61 · Status: done · Accepted: 2026-12-26

## Intent
`crawl_opcua()` finds tags at any depth, and a caller can tell a complete crawl from a partial or
failed one. `crawl_mqtt()` stops turning an error into a topic.

## What reading the code found
Reproduced with the published opcua-mcp 1.1.2:

| Server | `crawl_opcua(session)` today |
|---|---|
| Stopped | `[]`, no error |
| Tag at `Plant/Intake/Pump01/FlowRate` | not found; `Objects/Plant/Intake` is listed as if it were a tag |
| Folder the server can't read | listed as if it were a tag |
| 1200 tags in one folder | cut short, nothing says so |

- **A deeper tree isn't the answer.** At depth 5 and 6 the crawl hits the adapter's 1000-node cap even
  on a server with 2 tags of its own. The standard `Types` and `Server` folders use it up.
- **Going folder by folder works.** A trial that calls `browse` once per folder found the deep tag on
  1.1.0 and 1.1.2: 13 calls, 10 ms. It named the folder it couldn't read and the one cut short.
  Including the standard `Server` object raised that to 214 calls and added about 400 paths.
- **`crawl_mqtt()` returns `['error']`** when the adapter isn't connected. In waterworks-ai that is
  worse than an empty list, because it passes the "zero topics" check.
- The docstring's reason for avoiding `browse` is out of date. It returns an object now.

## Decisions (the issue's open questions)
- **Use `browse`, one folder at a time**, starting at Objects. Skip the standard `Server` object.
  Visit each node once, so links back to a parent can't loop.
- **List only variables.** Empty folders and objects are no longer returned as tags. A variable with
  properties is listed itself, where today only its properties are.
- **Return the same list, with a `problems` attribute.** `CrawlPaths` is a `list[str]` whose
  `problems` holds one line per folder that was unreadable or cut short. Empty means complete.
- **Raise `CrawlError` when nothing could be read:** the first call fails, or the connection is lost
  part-way. `crawl_mqtt()` raises it for any error.
- **No default depth.** `depth` still limits the crawl when given. A cap of 50,000 nodes stops a
  runaway crawl and is reported as a problem.
- **Follow `next_offset`** when the adapter sends it (adapters#48).

## Files that change
- `fieldworks/topology_builder/discovery.py`: all of the above, and the docstring.
- `fieldworks/topology_builder/__init__.py`: export `CrawlError` and `CrawlPaths`.
- `tests/fixtures/fake_adapter.py`: a `browse` handler with a deep plant, an unreadable folder, a cut
  folder, a loop and a lost connection. `get_node_tree` stays for the conformance tests.
- `tests/test_topology_builder_discovery.py`: tests first, then locked.
- `README.md`: one line on `problems`.

## Other repos
- **waterworks-ai:** a `CrawlError` already lands in `stats.opcua_error`, but wrapped by the MCP client,
  so it reads "unhandled errors in a TaskGroup". That and showing `problems` need a small change there. Issue to be drafted once this is released.
- **fieldworks-adapters:** adapters#48 makes folders over 1000 tags complete. Not required.

## Order of work
1. Failing tests. Commit and lock.
2. `crawl_mqtt()` errors, then the `browse` crawl.
3. Live check with 1.1.0 and 1.1.2, then waterworks-ai's own tests against this branch.
4. `scripts/verify.sh`, unlock, review against `REVIEW.md`.

## Risks
- **The list changes for the same server.** More real tags, no folders, no `Server` or `Types`
  entries. The only user in our repos matches `Instance/Attribute` inside a path, which still works.
  It belongs in the release notes.
- **Many small calls.** One per node, variables included (see Changes during build). 1,200 tags took
  0.45 s locally, but 5,000 nodes over a 20 ms link would take about 100 s.
- **New exceptions.** A caller that relied on `[]` for a dead server now gets an error.
- **opcua-mcp before 1.1.2** cuts folders over 500 tags without saying so. The crawl can't detect it.
  The README will name 1.1.2 as the version for complete crawls.

## Rejected alternatives
- **Raise the default depth:** hits the cap, as measured above.
- **`get_node_tree` per area, splitting when cut:** fewer calls, but it must re-read what was cut and
  still guess whether an object at the depth limit has children.
- **Raise on any gap:** one broken link on a server would block onboarding the rest of the plant.
- **Only log a warning:** the caller can't act on it or show it.

## Proof
- Tests for each row of the table, the loop, `depth`, `next_offset` and an MQTT error.
- Live on 1.1.2: the deep tag is found, the unreadable and the 1200-tag folder are in `problems`, and
  a stopped server raises.
- waterworks-ai's discovery tests pass against this branch.
- `scripts/verify.sh` ends with `VERIFY OK`.

## Changes during build
- **Variables are browsed too, not only folders.** A structured tag keeps its members under a variable,
  and stopping there would have missed them without saying so. Properties are listed as well, as before.
- **An error on a folder is checked against the root.** opcua-mcp gives an access-denied folder the same
  code as a lost connection. If the root still reads, it is a problem; if not, `CrawlError`.
- **The locked tests changed twice.** Before the fix, to add those two cases. After it, to unwrap the
  exception in the test helper: no expectation changed.
