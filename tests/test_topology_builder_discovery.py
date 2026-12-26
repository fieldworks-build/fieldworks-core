"""Tests for fieldworks.topology_builder.discovery against a fake stdio MCP adapter."""

import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

FAKE_ADAPTER = Path(__file__).parent / "fixtures" / "fake_adapter.py"


@pytest.mark.anyio
async def test_crawl_mqtt_returns_topic_names():
    from fieldworks.topology_builder.discovery import crawl_mqtt

    params = StdioServerParameters(
        command=sys.executable, args=[str(FAKE_ADAPTER), "conformant"]
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            topics = await crawl_mqtt(session)

    assert "Plant/WTP/Pump/RawWater_01/Flow" in topics
    assert "Plant/WTP/Pump/RawWater_01/Running" in topics


async def _with_adapter(mode, crawl):
    params = StdioServerParameters(
        command=sys.executable, args=[str(FAKE_ADAPTER), mode]
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            # An exception that leaves these blocks arrives wrapped in an
            # ExceptionGroup, so carry it out by hand.
            try:
                paths, error = await crawl(session), None
            except Exception as e:
                paths, error = None, e
    if error is not None:
        raise error
    return paths


async def _crawl_opcua(mode="conformant", **kwargs):
    from fieldworks.topology_builder import crawl_opcua

    return await _with_adapter(mode, lambda s: crawl_opcua(s, **kwargs))


@pytest.mark.anyio
async def test_crawl_opcua_finds_tags_at_any_depth():
    nodes = await _crawl_opcua()
    assert "Objects/Plant/Intake/Pump01/FlowRate" in nodes


@pytest.mark.anyio
async def test_crawl_opcua_lists_only_variables():
    """Not folders (empty or unreadable), methods, or the standard Server object."""
    nodes = await _crawl_opcua()
    assert {n for n in nodes if not n.startswith(("Objects/Paged", "Objects/Cut"))} == {
        "Objects/Plant/Intake/Pump01/FlowRate",
        "Objects/Plant/Intake/Pump01/Motor",
        "Objects/Plant/Intake/Pump01/Motor/Speed",
    }


@pytest.mark.anyio
async def test_crawl_opcua_visits_a_node_once():
    """Intake links back to Plant. Without a check this never ends."""
    nodes = await _crawl_opcua()
    assert len(nodes) == len(set(nodes))


@pytest.mark.anyio
async def test_crawl_opcua_reads_every_page():
    nodes = await _crawl_opcua()
    assert [n for n in nodes if "Paged" in n] == [
        f"Objects/Paged/T{i}" for i in range(5)
    ]


@pytest.mark.anyio
async def test_crawl_opcua_names_what_is_missing():
    nodes = await _crawl_opcua()
    assert "Objects/Cut/T0" in nodes
    assert len(nodes.problems) == 3
    problems = "\n".join(nodes.problems)
    assert "Objects/Cut" in problems
    assert "Objects/Gone" in problems and "TAG_NOT_FOUND" in problems
    # Same error code as a lost connection, but the rest can still be read.
    assert "Objects/Denied" in problems and "CONNECTION_ERROR" in problems


@pytest.mark.anyio
async def test_a_complete_crawl_has_no_problems():
    nodes = await _crawl_opcua(root_node="ns=2;s=Intake")
    assert "Pump01/FlowRate" in nodes
    assert nodes.problems == []
    # A plain list to callers that don't know about problems.
    assert isinstance(nodes, list)


@pytest.mark.anyio
async def test_crawl_opcua_depth_still_limits_the_crawl():
    shallow = await _crawl_opcua(root_node="ns=2;s=Plant", depth=2)
    assert shallow == []
    assert await _crawl_opcua(root_node="ns=2;s=Plant", depth=3) == [
        "Intake/Pump01/FlowRate",
        "Intake/Pump01/Motor",
    ]


@pytest.mark.anyio
async def test_crawl_opcua_stops_at_the_node_cap(monkeypatch):
    from fieldworks.topology_builder import discovery

    monkeypatch.setattr(discovery, "MAX_NODES", 8, raising=False)
    nodes = await _crawl_opcua()
    assert any("stopped after" in p for p in nodes.problems)


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["disconnected", "lost"])
async def test_crawl_opcua_raises_when_the_connection_is_gone(mode):
    from fieldworks.topology_builder import CrawlError

    with pytest.raises(CrawlError, match="CONNECTION_ERROR"):
        await _crawl_opcua(mode)


@pytest.mark.anyio
async def test_crawl_opcua_raises_when_the_root_cannot_be_read():
    from fieldworks.topology_builder import CrawlError

    with pytest.raises(CrawlError, match="TAG_NOT_FOUND"):
        await _crawl_opcua(root_node="ns=2;s=Gone")


@pytest.mark.anyio
async def test_crawl_mqtt_raises_on_an_error():
    """It used to return ["error"], as if that were a topic."""
    from fieldworks.topology_builder import CrawlError, crawl_mqtt

    with pytest.raises(CrawlError, match="CONNECTION_ERROR"):
        await _with_adapter("disconnected", crawl_mqtt)


@pytest.mark.anyio
async def test_crawl_mqtt_and_opcua_feed_infer_topology():
    """End-to-end: crawl (via fake adapter) -> infer_topology, using the real
    water-treatment-municipal template, proving the shapes are compatible."""
    from fieldworks.topology_builder.discovery import crawl_mqtt
    from fieldworks.topology_builder.inference import infer_topology, load_template

    template_path = (
        Path(__file__).parent.parent
        / "examples"
        / "waterworks"
        / "topology_builder"
        / "water-treatment-municipal.yaml"
    )
    template = load_template(template_path)

    params = StdioServerParameters(
        command=sys.executable, args=[str(FAKE_ADAPTER), "conformant"]
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            topics = await crawl_mqtt(session)

    results = infer_topology(topics, [], template)
    assert any(r["instance_id"] == "RawWater_01" for r in results)


@pytest.mark.anyio
async def test_discovered_instances_seed_into_graph(graph_client):
    """Full pipeline: crawl -> infer_topology -> GraphClient.seed_discovered_topology.
    infer_topology's instance shape (instance_id/ladybug_type_id/area_id/
    confidence_level/attributes[...]['tag']) was already designed to match
    seed_discovered_topology's expected input (M3) — this proves it end to end
    rather than just asserting the two shapes match on paper.
    """
    from fieldworks.topology_builder.discovery import crawl_mqtt
    from fieldworks.topology_builder.inference import infer_topology, load_template

    template_path = (
        Path(__file__).parent.parent
        / "examples"
        / "waterworks"
        / "topology_builder"
        / "water-treatment-municipal.yaml"
    )
    template = load_template(template_path)

    params = StdioServerParameters(
        command=sys.executable, args=[str(FAKE_ADAPTER), "conformant"]
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            topics = await crawl_mqtt(session)

    instances = infer_topology(topics, [], template)
    result = graph_client.seed_discovered_topology(
        facility_id="test-facility", facility_name="Test Facility", instances=instances
    )
    assert result["seeded_count"] == len(instances)
    assert result["errors"] == 0

    rows = graph_client.query_graph("MATCH (e:Equipment) RETURN e.id AS id")
    assert {r["id"] for r in rows} == {i["instance_id"] for i in instances}
    # Each with its area and type, or get_topology() leaves it out (gh-65).
    found = {r["equipment"] for r in graph_client.get_topology()}
    assert found == {i["instance_id"] for i in instances}
