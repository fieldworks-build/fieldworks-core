# fieldworks-core

The Fieldworks framework's Python package (`fieldworks-core` on PyPI, imported as `fieldworks`): the topology, aggregator and enterprise schemas, agent contracts (prompt builders, the verdict parser), memory clients, the topology builder, trust and audit, and the `fieldworks` CLI. [README.md](README.md) maps the modules. The normative contract is the spec (fieldworks-spec); tests check the spec, not waterworks-ai's behavior.

## How work flows here

1. **Intent** is a GitHub issue: problem, outcome, constraints, open questions. Assignee = in progress; a merged PR with `Closes #N` = done.
2. **Plan** before code. Features use the `plan-change` skill, which writes `docs/plans/gh-<n>-<slug>.md`; bugs use `fix-bug` (failing test first, then tests locked).
3. **Build** against the plan. If the work departs from it, update the plan file in the same commit.
4. **Verify**: `scripts/verify.sh` must end with `VERIFY OK`. Paste the output before calling anything done.
5. **Review** against `REVIEW.md` before merge.
6. **Parallel work**: one issue per git worktree (`claude --worktree gh-<n>`), and only when the plans touch different files. Assign each issue before starting.

**Contract changes cross repos.** The spec states a contract, core or the adapters implement it, and fieldworks-examples and waterworks-ai consume it. Open an issue in each repo the change reaches and link them; each repo's plan covers its own part.

The skills and hooks come from the `dev-workflow` plugin, which `.claude/settings.json` enables. Install it once per machine: `claude plugin marketplace add smslavin/dev-workflow`, then `claude plugin install dev-workflow@dev-workflow`. Its hooks read `.claude/workflow.json`: black runs on every edited `.py`, and `tests/` can't be edited while `.claude/state/tests-locked` exists.

## Boundaries: don't relitigate

- **Plant-agnostic.** No plant-specific logic or bundled plant content in `fieldworks/`. Equipment templates and topologies come from the caller. Tests may use waterworks-shaped fixtures: waterworks-ai is the reference implementation.
- **Provider-agnostic.** Core never imports a model provider's SDK (anthropic, openai, …). From a host's agent, core takes the contract: prompt builders, tool schemas, output parsers, pure helpers. The host keeps the agentic loop and the model client. A host-private protocol (an SSE event shape) comes in as a callable.
- **One verdict parser**: `fieldworks.agents.verdict.parse()`. Hosts call it and never regex verdict text.
- **Optional dependencies go in an extra** (`memory`, `knowledge`, `adapters`, `trust`). The base install is `pydantic` and `pyyaml`.
- **A file duplicated across repos** (a template here and in waterworks-ai) is usually a worked example plus a live copy, kept in step by a drift check in the consumer's CI. Read both repos' charters before proposing to package or merge them.

## Gotchas

- **Renaming or removing an MCP tool**: grep prompt text for the old name too, not just call sites. A prompt naming a tool that no longer exists fails silently: the model guesses instead (#33).
- **`MCPServer(lifespan=...)` re-runs on every SSE session**, not once per process. Guard one-time startup work (README, "Gotcha"; #34).

## Testing

```bash
scripts/verify.sh          # black --check, bandit -ll on fieldworks/, pytest -m "not slow"
scripts/verify.sh --setup  # .venv with CI's extras: dev, memory, knowledge, adapters
```

Healthy output ends with `VERIFY OK` (~385 passed in ~35s). Tests live in `tests/test_<module>.py`, fixtures in `tests/fixtures/`. `slow` tests download model weights and stay out of verify. If a test fails, fix the code, not the test; never skip or delete a failing test.

## Releasing

Bump `version` in `pyproject.toml`; publishing a GitHub release runs `publish.yml` (PyPI). Consumers pin core: waterworks-ai per service, fieldworks-examples in `requirements.txt`, fieldworks-adapters' conformance job. A release that changes behavior names which of them must bump.
