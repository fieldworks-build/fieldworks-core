"""Minimal fake MCP stdio adapter for exercising fieldworks.adapters.conformance
without a real Rust adapter binary or a live broker.

Usage: python fake_adapter.py <conformant|broken|timeout|empty|malformed|novalues|disconnected|lost>

conformant implements the nine-tool contract correctly. broken deliberately
violates it in a few ways (missing tool, no tool annotations, wrong error
code, malformed get_server_info) so tests can assert the conformance suite
actually catches regressions instead of always passing. empty carries no
tags at all, like an empty test broker. malformed gets the known-tag data
wrong: descriptors missing fields, a bad VQT, unordered history, an empty
scan, a tree whose values lack their quality, and an out-of-range write that
goes through. novalues has a tree without values, like modbus-mcp.

Crawl modes: disconnected answers every tool with CONNECTION_ERROR, and
lost does so from the third browse on.
"""

import asyncio
import json
import sys

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

MODE = sys.argv[1] if len(sys.argv) > 1 else "conformant"

_EMPTY_SCHEMA = {"type": "object", "properties": {}}
_TREE_SCHEMA = {
    "type": "object",
    "properties": {"include_values": {"type": "boolean"}},
}

_CONFORMANT_TOOLS = [
    "connect",
    "disconnect",
    "discover_tags",
    "scan",
    "get_topic_tree",
    "read_tag",
    "read_tag_history",
    "write_tag",
    "get_server_info",
]
_READ_ONLY = types.ToolAnnotations(read_only_hint=True, open_world_hint=True)
_ANNOTATIONS = {
    "connect": types.ToolAnnotations(read_only_hint=False, destructive_hint=False),
    "disconnect": types.ToolAnnotations(read_only_hint=False, destructive_hint=False),
    "write_tag": types.ToolAnnotations(read_only_hint=False, destructive_hint=True),
}
# The one tag the fake surface carries. Engineering range is -1000..1000;
# normal_range is the narrower operating band.
TAG = "Plant/WTP/Pump/RawWater_01/Flow"
_DESCRIPTOR = {
    "tag_id": TAG,
    "name": "Flow",
    "description": "Raw water flow",
    "units": "m3/h",
    "data_type": "float",
    "writable": True,
    "process_area": "intake",
    "equipment_id": "RawWater_01",
    "normal_range": {"min": 10.0, "max": 90.0},
}


def _vqt(ts: str, value: float = 42.0) -> dict:
    return {
        "tag_id": TAG,
        "value": value,
        "quality": "good",
        "timestamp": ts,
        "units": "m3/h",
    }


def _error(code: str, tag_id) -> types.CallToolResult:
    return _result(
        {"error": {"code": code, "message": code.lower(), "tag_id": tag_id}},
        is_error=True,
    )


OBJECTS = "ns=0;i=85"


def _node(node_id: str, name: str, node_class: str = "Object") -> dict:
    return {
        "node_id": node_id,
        "browse_name": name,
        "display_name": name,
        "node_class": node_class,
    }


def _tags(folder: str, first: int, last: int) -> list:
    return [
        _node(f"ns=2;s={folder}.{i}", f"T{i}", "Variable") for i in range(first, last)
    ]


# opcua-mcp's browse, one level at a time: node -> children.
_ADDRESS_SPACE = {
    OBJECTS: [
        _node("i=2253", "Server"),
        _node("ns=2;s=Plant", "Plant"),
        _node("ns=2;s=Paged", "Paged"),
        _node("ns=2;s=Cut", "Cut"),
        _node("ns=2;s=Gone", "Gone"),
        _node("ns=2;s=Denied", "Denied"),
        _node("ns=2;s=Empty", "Empty"),
    ],
    "i=2253": [_node("i=2254", "ServerArray", "Variable")],
    "ns=2;s=Plant": [_node("ns=2;s=Intake", "Intake")],
    # Links back to its parent, as OPC-UA allows.
    "ns=2;s=Intake": [
        _node("ns=2;s=Pump01", "Pump01"),
        _node("ns=2;s=Plant", "Plant"),
    ],
    "ns=2;s=Pump01": [
        _node("ns=2;s=Pump01.FlowRate", "FlowRate", "Variable"),
        _node("ns=2;s=Pump01.Start", "Start", "Method"),
        _node("ns=2;s=Pump01.Motor", "Motor", "Variable"),
    ],
    # A structured tag: its members are variables under a variable.
    "ns=2;s=Pump01.Motor": [_node("ns=2;s=Pump01.Motor.Speed", "Speed", "Variable")],
    "ns=2;s=Paged": _tags("Paged", 0, 5),
    "ns=2;s=Cut": _tags("Cut", 0, 2),
    "ns=2;s=Empty": [],
}
_browses = 0


def _browse(arguments: dict) -> types.CallToolResult:
    node = arguments.get("node_id", OBJECTS)
    if node == "ns=2;s=Gone":
        return _error("TAG_NOT_FOUND", node)
    # What opcua-mcp gives for BadUserAccessDenied: the same code as for a
    # lost connection.
    if node == "ns=2;s=Denied":
        return _error("CONNECTION_ERROR", node)
    children = _ADDRESS_SPACE.get(node, [])
    # Cut has more tags, but this adapter can't return them.
    if node == "ns=2;s=Cut":
        return _result({"entries": children, "truncated": True})
    offset = arguments.get("offset", 0)
    end = offset + 2 if node == "ns=2;s=Paged" else len(children)
    page = {"entries": children[offset:end], "truncated": end < len(children)}
    if page["truncated"]:
        page["next_offset"] = end
    return _result(page)


# Deliberately drops write_tag to trip the tool-discovery check.
_BROKEN_TOOLS = [t for t in _CONFORMANT_TOOLS if t != "write_tag"]


def _result(payload, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload))],
        structuredContent=payload,
        isError=is_error,
    )


# mcp 2.0's low-level Server registers request handlers as constructor kwargs
# (on_list_tools / on_call_tool) instead of decorators applied after
# construction, so these have to exist before Server(...) is called — see
# fieldworks-adapters' mcp-aggregator for the same migration.


async def _list_tools(ctx, params) -> types.ListToolsResult:
    names = _BROKEN_TOOLS if MODE == "broken" else _CONFORMANT_TOOLS
    return types.ListToolsResult(
        tools=[
            types.Tool(
                name=name,
                description=name,
                inputSchema=(
                    _TREE_SCHEMA if name == "get_topic_tree" else _EMPTY_SCHEMA
                ),
                # broken declares none, like the adapters before
                # fieldworks-adapters#15.
                annotations=(
                    None if MODE == "broken" else _ANNOTATIONS.get(name, _READ_ONLY)
                ),
            )
            for name in names
        ]
    )


async def _call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    name = params.name
    arguments = params.arguments or {}
    tag_id = arguments.get("tag_id")

    global _browses
    _browses += name == "browse"
    if MODE == "disconnected" or (MODE == "lost" and _browses > 2):
        return _error("CONNECTION_ERROR", None)
    if name == "browse":
        return _browse(arguments)

    # The known-tag surface. Unknown tags fall through to the original
    # error-path behavior below.
    if name == "discover_tags":
        if MODE == "empty":
            return _result({"tags": []})
        if MODE == "malformed":
            return _result({"tags": [{"tag_id": TAG, "writable": "yes"}]})
        return _result({"tags": [_DESCRIPTOR]})
    if name == "scan":
        if MODE in ("empty", "malformed"):
            return _result({"entries": []})
        return _result({"entries": [{"topic": TAG, "value": 42.0}]})
    if name == "read_tag" and tag_id == TAG and MODE != "empty":
        if MODE == "malformed":
            return _result({**_vqt("2026-01-01 00:00:00"), "quality": "ok"})
        return _result(_vqt("2026-01-01T00:00:00.000Z"))
    if name == "read_tag_history" and tag_id == TAG and MODE != "empty":
        first, second = "2026-01-01T00:00:00.000Z", "2026-01-01T00:01:00.000Z"
        if MODE == "malformed":
            first, second = second, first
        return _result({"values": [_vqt(first, 41.0), _vqt(second, 42.0)]})
    if name == "write_tag" and tag_id == TAG:
        if MODE == "malformed" or -1000 <= arguments.get("value", 0) <= 1000:
            return _result({**_vqt("2026-01-01T00:00:00.000Z"), "operator_id": "x"})
        return _error("INVALID_VALUE", tag_id)
    if name == "connect":
        return _result(
            {
                "connected": True,
                "server_name": "fake-adapter",
                "protocol_version": "1.0",
                "timestamp": "2026-01-01T00:00:00.000Z",
            }
        )

    if name == "get_server_info":
        info = {
            "server_name": "fake-adapter",
            "protocol": "FAKE",
            "protocol_version": "1.0",
            "connected": False,
            "connection_state": "disconnected",
            "capabilities": _BROKEN_TOOLS if MODE == "broken" else _CONFORMANT_TOOLS,
            "uptime_seconds": 0,
            "last_error": None,
        }
        if MODE == "broken":
            del info["capabilities"]  # trips the response-shape check
        return _result(info)

    if name == "get_topic_tree" and MODE == "empty":
        return _result({})

    # What opcua-mcp returned before 1.1.1.
    if name == "get_topic_tree" and MODE == "malformed":
        return _result(
            {
                "Plant": {
                    "Flow": {"value": 42.0},
                    "Level": {"node_id": "x", "error": "no answer"},
                }
            }
        )

    if name == "get_topic_tree":
        # Real shape (mqtt-mcp's build_topic_tree): no "children" wrapper —
        # each level is either a leaf dict (has "tag_id") or a plain map of
        # further segments.
        values = arguments.get("include_values") and MODE != "novalues"

        def leaf(tag: str) -> dict:
            reading = _vqt("2026-01-01T00:00:00.000Z") if values else {}
            return {**reading, "tag_id": tag}

        return _result(
            {
                "Plant": {
                    "WTP": {
                        "Pump": {
                            "RawWater_01": {
                                "Flow": leaf("Plant/WTP/Pump/RawWater_01/Flow"),
                                "Running": leaf("Plant/WTP/Pump/RawWater_01/Running"),
                            }
                        }
                    }
                }
            }
        )

    if name == "get_node_tree":
        # Real opcua-mcp wraps the tree in {"tree": ..., "node_count": ...,
        # "truncated": ...} (fieldworks-adapters/opcua-mcp/src/server.rs) — this
        # fixture used to return the tree bare, which masked a real unwrapping
        # bug in crawl_opcua (fieldworks-core, fixed alongside this fixture).
        tree = {
            "Plant": {
                "node_id": "ns=2;s=Plant",
                "node_class": "Object",
                "children": {
                    "Pump": {
                        "node_id": "ns=2;s=Plant.Pump",
                        "node_class": "Object",
                        "children": {
                            "Flow": {
                                "node_id": "ns=2;s=Plant.Pump.Flow",
                                "node_class": "Variable",
                            },
                            "Running": {
                                "node_id": "ns=2;s=Plant.Pump.Running",
                                "node_class": "Variable",
                            },
                        },
                    }
                },
            }
        }
        return _result({"tree": tree, "node_count": 4, "truncated": False})

    if name == "read_tag":
        # "timeout" mode: some protocols (MQTT) can't tell "doesn't exist"
        # apart from "hasn't published recently" and can only time out —
        # exercises the TIMEOUT branch of the not-found check, which
        # TAG_NOT_FOUND-returning "conformant" mode doesn't reach.
        if MODE == "broken":
            code = "SOMETHING_ELSE"
        elif MODE == "timeout":
            code = "TIMEOUT"
        else:
            code = "TAG_NOT_FOUND"
        return _result(
            {
                "error": {
                    "code": code,
                    "message": "not found",
                    "tag_id": arguments.get("tag_id"),
                }
            },
            is_error=True,
        )

    if name == "write_tag":
        return _result(
            {
                "error": {
                    "code": "TAG_NOT_WRITABLE",
                    "message": "not writable",
                    "tag_id": arguments.get("tag_id"),
                }
            },
            is_error=True,
        )

    if name == "read_tag_history":
        if MODE == "broken":
            return _result(
                {
                    "error": {
                        "code": "HISTORY_UNAVAILABLE",
                        "message": "no history",
                        "tag_id": arguments.get("tag_id"),
                    }
                },
                is_error=True,
            )
        # "values" wraps the VQT list — a bare array isn't valid
        # structuredContent per the MCP spec (fieldworks-adapters#2/#4).
        return _result(
            {
                "values": [
                    {
                        "tag_id": arguments.get("tag_id"),
                        "value": 1.0,
                        "quality": "good",
                        "timestamp": "2026-01-01T00:00:00.000Z",
                        "units": "",
                    }
                ]
            }
        )

    return _result(
        {"error": {"code": "TAG_NOT_FOUND", "message": "unknown tool"}}, is_error=True
    )


server = Server("fake-adapter", on_list_tools=_list_tools, on_call_tool=_call_tool)


async def main() -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
