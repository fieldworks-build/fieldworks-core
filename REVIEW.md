# Review instructions

Use for every change before merge (`/code-review`, or any review pass). Tag each
finding with its pass.

## Passes

- **Bugs**: logic errors, broken edge cases, streaming vs final parsing paths
  (`parse(final=False)`), async behavior in `federated_read()` and the memory sync loop.
- **Contract**: does the change alter behavior the spec defines (topology schema,
  verdict blocks, trust records, conformance checks) without a linked fieldworks-spec
  issue? Does a public function change signature or meaning without the release naming
  the consumers that must bump?
- **Trust and audit** (`fieldworks/trust/`): can an action execute in SUPERVISED mode
  without an approval? Does any record lose `operator_id` or `auth_method`, or let a
  trust-mode decision look like an operator's? Does the hash chain still verify across
  rotation? Does a bad key ever fall back to plaintext?
- **Boundaries**: plant-specific logic or content in `fieldworks/`; an import of a model
  provider SDK; a new dependency in the base install instead of an extra.
- **Plan compliance**: the diff matches `docs/plans/gh-<n>-*.md` for the issue the PR
  closes: files, order, proof. Unplanned files changed, or "Proof" items not
  demonstrated, are Important.

## What Important means

Important: would break a consumer, contradict the spec, weaken the trust or audit
guarantees, or contradict the accepted plan. Everything else, including style and
naming, is a Nit.

## Cap the nits

At most five nits; summarize the rest as a count.

## Do not report

`uv.lock`, `*.egg-info/`, and anything black or bandit already enforce in CI.
