# fieldworks-core

Core components for the Fieldworks industrial AI framework.

- `fieldworks.topology` — load and validate `topology.yaml` (plant model schema, Part II)
- `fieldworks.agents` — `build_specialist_prompt()`, `build_specialists()`, `build_orchestrator_system()`; `specialist_question()` adds to the operator's question which area and units are this Specialist's part: send it instead of the bare question. `fieldworks.agents.verdict` holds the FINDINGS/SUMMARY output contract (spec Part III, Verdict Blocks) — the templates the prompts embed and `parse()`, the one parser for them. Its `units` lists the affected units of a finding
- `fieldworks.aggregator` — load and validate `aggregator.json` (connection model, Part II)
- `fieldworks.memory` — `GraphClient`/`AnalyticalClient`/`SpecialistMemory` (LadybugDB graph + DuckDB analytical + file-based specialist memory) and `KnowledgeClient` (DuckDB+VSS document retrieval/RAG over facility docs) — requires the `memory`/`knowledge` extras, see below. `GraphClient.seed_discovered_topology()` commits a discovery all or nothing: it matches each unit to the graph's by tag, then by ID or name, refuses an unclear match, and returns what changed in `units` and what it couldn't link in `problems`. `dry_run=True` returns the same without writing. `record_incident()`, `record_observation()` and `get_equipment_history()` take a unit's ID or name, and raise `UnknownUnitError` if the graph has no such unit or the name fits several
- `fieldworks.topology_builder` — MQTT/OPC-UA discovery and topology inference (`crawl_mqtt`, `crawl_opcua`, `infer_topology`). A crawl that fails raises `CrawlError`; `crawl_opcua`'s result lists what it couldn't read in `problems`, empty when complete. That needs opcua-mcp 1.1.2 or later: older ones cut folders over 500 tags without saying so, and 1.2.0 reads folders over 1000 tags in full
- `fieldworks.trust` — propose/approve/execute intercept and hash-chained audit trail across the four trust modes, with honest approver records (`operator_id` + `auth_method`) and the startup trust-mode record
- `fieldworks.enterprise` — load and validate `enterprise.yaml` (multi-plant registry, Part V) and `federated_read()` across plants; the cross-plant orchestrator's contract is in `fieldworks.agents` (`build_enterprise_system()`, `ENTERPRISE_TOOLS`)

## Install

```bash
pip install fieldworks-core
```

### Optional extras

| Extra | Adds | Unlocks |
|---|---|---|
| `memory` | `ladybug`, `duckdb`, `influxdb-client`, `pytz` | `GraphClient`, `AnalyticalClient`, `SpecialistMemory`, `MemoryClient` |
| `knowledge` | `duckdb`, `fastembed`, `pypdf` | `KnowledgeClient`, `FastEmbedProvider` — document ingestion/retrieval (RAG) |
| `adapters` | `mcp>=2.0` | `fieldworks test-adapter` CLI conformance checks |
| `trust` | `cryptography` | Hash-chained, encrypted audit log |

`memory` and `knowledge` are independent — a docs-only deployment can `pip install fieldworks-core[knowledge]` without pulling in `ladybug`/`influxdb-client`.

```bash
pip install fieldworks-core[memory,knowledge]
```

## Usage

```python
from fieldworks.topology import load, validate
from fieldworks.agents import build_specialist_prompt, build_specialists

topology = load("topology.yaml")
result = validate(topology)
if result.warnings:
    for w in result.warnings:
        print(f"warning: {w}")

specialists = build_specialists(topology)
```

Knowledge/RAG over facility documentation (`pip install fieldworks-core[knowledge]`):

```python
from fieldworks.memory import KnowledgeClient, KnowledgeConfig, FastEmbedProvider

knowledge = KnowledgeClient(
    KnowledgeConfig(db_path="knowledge.duckdb"),
    embedding_provider=FastEmbedProvider(),  # local ONNX, no API key
)
knowledge.ingest_directory("facility-docs/")  # .md, .txt, text-layer .pdf

excerpts = knowledge.query("what is the maximum flow rate for the intake pump?", top_k=3)
```

Service logging — a rotating `logs/<name>.log` next to the service plus the console, in one format (5 MB × 3 by default; `FIELDWORKS_LOG_MAX_BYTES` / `FIELDWORKS_LOG_BACKUPS` override):

```python
from fieldworks.service_logging import setup_logging

setup_logging(__file__, "audit_mcp")  # console defaults to stderr; pass console=sys.stdout to change
```

`.env` checks — call just before `load_dotenv()` to log a warning when a key is defined on more than one line (python-dotenv uses the last) or when a shell export overrides the file. Keys and line numbers only, never values:

```python
from dotenv import find_dotenv, load_dotenv
from fieldworks.service_env import check_env_file, env_source

check_env_file(find_dotenv())
load_dotenv()
env_source("ANTHROPIC_API_KEY")  # "the process environment" or "<path> line N"
```

Multi-plant enterprise (spec Part V). `load()` enforces the structural rules; `validate()` checks each site's `topology_file` declares the same `facility.site_id`:

```python
from fieldworks.enterprise import load, validate, federated_read, SiteUnavailable

enterprise = load("enterprise.yaml")
result = validate(enterprise, base_dir=".")  # dir holding enterprise.yaml

async def fetch(site_id, site):           # your transport, one plant at a time
    if not site.aggregator_url:
        raise SiteUnavailable("no aggregator_url in enterprise.yaml")
    return await ask_plant_audit_history(site.aggregator_url)

history = await federated_read(enterprise.sites(), fetch, timeout=30)
history.records       # every plant's records, sorted by ts, each with site_id
history.unavailable   # {site_id: reason} — a dead plant is unknown, never "no history"
```

The cross-plant orchestrator's agentic loop and model client stay in the host, as Cascade's and Deadband's do; core provides its contract — `build_enterprise_system(enterprise)`, `ENTERPRISE_TOOLS` (`get_plant_status`, `diagnose_plant`, nothing else), and `format_plant_summary()` / `format_plant_unknown()` for what each tool returns.

Verdict blocks (spec Part III). Specialist prompts end with the FINDINGS instruction and the orchestrator prompt carries the SUMMARY one, so a host only parses:

```python
from fieldworks.agents.verdict import parse, most_severe_status

v = parse(response_text)              # last complete FINDINGS/SUMMARY block, or None
v["status"], v["status_note"]         # always one of STATUSES; a qualifier after it, or None
v["confidence"], v["points"]          # points: top-level bullets only
v["units"]                            # affected units, as written; [] = none, None = it doesn't say
parse(text_so_far, final=False)       # while streaming: only once a complete line closes the block
most_severe_status(["Normal", "Fault Detected"])   # unknown statuses rank ≥ "Anomaly Detected"
```

On an operator's follow-up question, add `FOLLOW_UP_INSTRUCTION` after the rest of the system prompt: the agent answers the question and writes a block only if the status changed or a new diagnosis was asked for. `parse()` then returns `None` on most follow-ups, which means the last reported status stands, not that a verdict is missing. Send it as its own system block after a cached one, so the cached prefix still matches. Don't add it for a Specialist you dispatch to diagnose.

Old readings (spec Part III). Every Specialist prompt says that a reading marked `stale` is never current and never decides a status. Smaller models don't follow that reliably on their own, so add a note that names the signals with no live reading:

```python
from fieldworks.agents import LiveSignals

signals = LiveSignals(topology)          # one per question, shared by its Specialists
signals.see(tool_result)                 # every result a Specialist gets: dict or JSON text
signals.specialist_note(area_id)         # put it right after the tool results
signals.orchestrator_note()              # put it after the findings, in Cascade's input
signals.silent_units()                   # unit IDs with no live reading at all
```

Both notes are `""` when there is nothing to say. If you ask a model for a missing FINDINGS block, include the Specialist's note there too: that call sees no readings. Pass results before you shorten them, since cut-off JSON is ignored.

Results are matched to units by the tag IDs in `tag_bindings`, so those must be the IDs the adapter returns. A bound signal that no result mentions isn't in the note. The adapter must report `stale` (fieldworks-adapters 1.1.0 or later); without it, an `uncertain` reading counts as not live. If you write your own Historian prompt, add `STOPPED_DATA_INSTRUCTION` to it.

### Air-gapped deployment

`KnowledgeClient` hits the network on first use for two things: DuckDB's
`vss` extension (fetched from DuckDB's extension repository) and
`FastEmbedProvider`'s ONNX model weights (fetched from Hugging Face Hub,
~130MB for the default model). Both cache locally after the first fetch, so
a deployment that pre-warms the cache while online never needs egress at
runtime.

Pre-fetch once, online:

```bash
python -c "
from fastembed import TextEmbedding
TextEmbedding(model_name='BAAI/bge-small-en-v1.5', cache_dir='./vendor/fastembed')
"
python -c "
import duckdb
con = duckdb.connect()
con.execute(\"SET extension_directory = './vendor/duckdb-extensions'\")
con.execute('INSTALL vss')
"
```

Bake `./vendor/` into the deployment image, then point the client at it at
runtime:

```python
knowledge = KnowledgeClient(
    KnowledgeConfig(
        db_path="knowledge.duckdb",
        extension_directory="./vendor/duckdb-extensions",
    ),
    embedding_provider=FastEmbedProvider(
        cache_dir="./vendor/fastembed",
    ),
)
```

Set `HF_HUB_OFFLINE=1` in the runtime environment to make the no-network
guarantee explicit — fastembed respects it and fails loudly instead of
attempting a network call if the cache is somehow cold.

No HNSW index in v1: DuckDB's HNSW index requires an experimental
persistence flag for on-disk databases. A brute-force `array_cosine_distance`
scan is correct and fast at facility-doc corpus scale (hundreds to low
thousands of chunks); revisit if a deployment's corpus grows much larger.

## CLI

```bash
fieldworks validate topology.yaml
fieldworks validate topology.yaml --aggregator aggregator.json
fieldworks test-adapter --command mqtt-mcp   # nine-tool contract, incl. readOnly/destructive tool annotations
fieldworks test-adapter --command opcua-mcp --host 127.0.0.1 --port 4840   # + live checks
fieldworks validate-enterprise enterprise.yaml   # Part V registry rules + each site's topology
```

With `--host`, `test-adapter` also checks error codes, `discover_tags` descriptors, and, for a known tag (`--tag`, else the first discovered), the VQT from `read_tag`, ordered history, a non-empty `browse`/`scan`, a structured tree and the values in it. A surface with no tags skips the known-tag checks. A `scan` that needs protocol-specific arguments takes them as `--scan-args '{"register_type": "holding", "start_address": 100, "count": 4}'`. `--write-tag TAG --invalid-value VALUE` checks that an out-of-range write is refused with `INVALID_VALUE`. It sends a real write, so it only runs when asked.

## Gotcha: MCP server `lifespan=` runs per SSE session, not per process

If you build an `MCPServer` (from the upstream `mcp` SDK) with a `lifespan=`
context manager for one-time startup work — seeding a graph, starting a
background sync task, ingesting docs — guard it. Under the SSE transport,
`Server.run()` re-enters `lifespan` on every new connection, not once at
process start. A client that opens a fresh SSE session per tool call (a
common pattern) re-runs your "startup" code on every call, and if that
includes `asyncio.create_task(...)`, the tasks are never cancelled and leak
without bound.

Guard with a module-level flag:

```python
_started = False

@asynccontextmanager
async def _lifespan(server: MCPServer) -> AsyncIterator[None]:
    global _started
    if not _started:
        _started = True
        ...  # one-time startup work
    yield
```

This bit [fieldworks-core#34](https://github.com/fieldworks-build/fieldworks-core/issues/34):
memory-mcp accumulated one `AnalyticalClient.sync_loop()` task per SSE
session, degrading to DuckDB lock contention after enough tool calls.
`fieldworks-core` doesn't wrap `MCPServer` itself today, so there's no
framework-level code to patch — this note exists so the guard lands by
default whenever `memory-mcp`'s `server.py` is extracted into
`fieldworks/memory/`. (`mcp-aggregator` was checked and is not exposed: it
never passes `lifespan=` to the low-level `Server`, and its Starlette-level
`lifespan=` runs once per process via the real ASGI lifespan protocol, not
per connection.)
