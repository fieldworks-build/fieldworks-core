"""Topology discovery via the FieldworksAdapter MCP tool contract.

Crawls call an already-connected mcp.ClientSession for a protocol adapter
(mqtt-mcp / opcua-mcp) rather than owning protocol clients directly. The
caller owns the session's lifecycle (stdio subprocess, aggregator SSE
connection, whatever), so this module has no transport or process-management
concerns of its own.

MQTT is one get_topic_tree call. OPC-UA is one browse call per node, not one
get_node_tree call: that tool stops at a depth and at 1000 nodes, and the
standard Server and Types folders use those up before a plant's own tags.
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp import ClientSession


# OPC-UA's standard Objects folder, and the Server object every server has in
# it (diagnostics, not plant tags).
OBJECTS_FOLDER = "ns=0;i=85"
SERVER_OBJECT = {"i=2253", "ns=0;i=2253"}
# Stops a runaway crawl.
MAX_NODES = 50_000


class CrawlError(RuntimeError):
    """The crawl failed, so there is no list of paths to rely on."""


class CrawlPaths(list[str]):
    """The paths a crawl found. `problems` says what it couldn't read, one
    line per folder; empty means the crawl is complete.
    """

    def __init__(self, paths=(), problems=()):
        super().__init__(paths)
        self.problems: list[str] = list(problems)


def _payload(result: Any) -> Any:
    """Extract the JSON payload from a CallToolResult, preferring structured_content."""
    if result.structured_content is not None:
        return result.structured_content
    if result.content:
        first = result.content[0]
        text = getattr(first, "text", None)
        if text:
            import json

            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return None
    return None


async def _call(session: "ClientSession", tool: str, params: dict[str, Any]) -> dict:
    """The tool's result object. Raises CrawlError if there isn't one."""
    result = await session.call_tool(tool, params)
    payload = _payload(result)
    if not result.is_error and isinstance(payload, dict):
        return payload
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        raise CrawlError(f"{tool}: {error.get('code')}: {error.get('message')}")
    raise CrawlError(f"{tool}: {payload!r}")


async def crawl_mqtt(
    session: "ClientSession", topic_prefix: str | None = None
) -> list[str]:
    """Return all MQTT topics observed during a full topic-tree dump.

    Calls the adapter's `get_topic_tree` tool, which returns a nested object
    keyed by topic segment. Flattened here to '/'-joined leaf paths — these
    reconstruct the original topic strings exactly, since the adapter builds
    the tree by splitting each topic on '/' in the first place.

    Raises CrawlError if the adapter reports an error.
    """
    params: dict[str, Any] = {}
    if topic_prefix is not None:
        params["topic_prefix"] = topic_prefix

    tree = await _call(session, "get_topic_tree", params)

    topics: list[str] = []
    _flatten_topic_tree(tree, "", topics)
    return topics


async def crawl_opcua(
    session: "ClientSession",
    root_node: str | None = None,
    depth: int | None = None,
) -> CrawlPaths:
    """Return the path of every variable under `root_node`, at any depth.

    Paths are '/'-joined display names (not NodeIds: display names are what
    fieldworks.topology_builder.inference pattern-matches against, same as the
    MQTT topic strings). They start at "Objects", or just below `root_node` if
    given. `depth` limits how many levels below the root to read.

    Whatever couldn't be read is in the result's `problems`. Raises CrawlError
    if the root can't be read or the connection is lost.
    """
    root = root_node or OBJECTS_FOLDER
    prefix = "" if root_node else "Objects/"
    paths = CrawlPaths()
    # Nodes can link back to a parent, or be linked from two.
    seen = {root}
    queue = deque([(root, prefix, 1)])

    while queue:
        node, prefix, level = queue.popleft()
        try:
            children, problem = await _browse_all(session, node)
        except CrawlError as e:
            # A folder that can't be read, or a lost connection? Adapters may
            # give both the same error code, so see if the root still reads.
            if node == root:
                raise
            await _call(session, "browse", {"node_id": root})
            children, problem = [], str(e)
        if problem:
            paths.problems.append(f"{prefix.rstrip('/') or root}: {problem}")

        for child in children:
            node_id = child["node_id"]
            if node_id in seen or node_id in SERVER_OBJECT:
                continue
            if len(seen) >= MAX_NODES:
                paths.problems.append(f"stopped after {MAX_NODES} nodes")
                return paths
            seen.add(node_id)
            path = prefix + child["display_name"]
            if child["node_class"] == "Variable":
                paths.append(path)
            # Variables too: a structured tag's members are below it.
            if depth is None or level < depth:
                queue.append((node_id, path + "/", level + 1))
    return paths


async def _browse_all(
    session: "ClientSession", node: str
) -> tuple[list[dict], str | None]:
    """A node's children, and what's wrong if some are missing."""
    children: list[dict] = []
    params: dict[str, Any] = {"node_id": node}
    while True:
        page = await _call(session, "browse", params)
        children += page.get("entries", [])
        if not page.get("truncated"):
            return children, None
        # Adapters that can't continue leave next_offset out.
        offset = page.get("next_offset")
        if offset is None or offset <= params.get("offset", 0):
            return children, f"only the first {len(children)} nodes could be read"
        params["offset"] = offset


def _flatten_topic_tree(tree: dict, prefix: str, out: list[str]) -> None:
    """MQTT's get_topic_tree shape: each dict is *either* a leaf value (has a
    'tag_id' key) *or* a map of further segments — there's no explicit
    'children' wrapper the way OPC-UA's tree has, so a 'tag_id' key is the
    leaf marker instead.
    """
    for name, entry in tree.items():
        path = f"{prefix}/{name}" if prefix else name
        if isinstance(entry, dict) and "tag_id" not in entry:
            _flatten_topic_tree(entry, path, out)
        else:
            out.append(path)
