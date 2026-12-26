"""Commit a discovered topology to a graph that may already hold the plant.

plan_commit() reads the graph and decides what a commit would do. apply_commit()
does it, all or nothing. A dry run is the first without the second.

Discovery and the graph name the same unit differently ("RawWater_01" and
"raw_water_pump_1"), so units are matched by their tags first. A tag is also
where a control write goes, so an unclear match is refused, never guessed.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable

import ladybug as lb

Read = Callable[..., list[dict]]


@dataclass
class Plan:
    """What a commit does: `result` for the caller, `writes` for the graph."""

    result: dict[str, Any]
    writes: list[tuple[str, dict[str, Any]]]


@dataclass
class _Binding:
    id: str
    tag: str
    attribute_id: str
    attribute_name: str


@dataclass
class _Unit:
    id: str
    name: str
    types: list[str] = field(default_factory=list)
    areas: list[str] = field(default_factory=list)
    bindings: list[_Binding] = field(default_factory=list)


class _Unclear(Exception):
    """This instance can't be saved. The message says why."""


def _normal(name: str) -> str:
    """The same for "DischargePressure", "discharge_pressure" and "Discharge
    Pressure"."""
    return "".join(c for c in name.casefold() if c.isalnum()) or name


def _find(name: str, attributes: dict[str, str]) -> str:
    """The ID of the attribute with this name, or "". `attributes` is ID to
    name. A loose match counts only if there is just one."""
    exact = [id for id, n in attributes.items() if n == name]
    loose = [id for id, n in attributes.items() if _normal(n) == _normal(name)]
    found = exact or loose
    return found[0] if len(found) == 1 else ""


class _Graph:
    """The part of the graph a commit reads."""

    def __init__(self, read: Read):
        self.facilities = [
            r["id"] for r in read("MATCH (f:Facility) RETURN f.id AS id")
        ]
        self.areas = {r["id"] for r in read("MATCH (a:ProcessArea) RETURN a.id AS id")}
        # type ID -> attribute ID -> attribute name
        self.types: dict[str, dict[str, str]] = {
            r["id"]: {} for r in read("MATCH (t:EquipmentType) RETURN t.id AS id")
        }
        for r in read(
            "MATCH (t:EquipmentType)-[:DEFINES_ATTRIBUTE]->(a:Attribute) "
            "RETURN t.id AS type, a.id AS id, a.name AS name"
        ):
            self.types[r["type"]][r["id"]] = r["name"] or ""

        self.units = {
            r["id"]: _Unit(r["id"], r["name"] or "")
            for r in read("MATCH (e:Equipment) RETURN e.id AS id, e.name AS name")
        }
        for r in read(
            "MATCH (e:Equipment)-[:IS_TYPE]->(t:EquipmentType) "
            "RETURN e.id AS unit, t.id AS id"
        ):
            self.units[r["unit"]].types.append(r["id"])
        for r in read(
            "MATCH (a:ProcessArea)-[:CONTAINS_EQUIPMENT]->(e:Equipment) "
            "RETURN e.id AS unit, a.id AS id"
        ):
            self.units[r["unit"]].areas.append(r["id"])

        self.units_by_tag: dict[str, set[str]] = defaultdict(set)
        for r in read(
            "MATCH (e:Equipment)-[:BINDS_ATTRIBUTE]->(b:TagBinding) "
            "OPTIONAL MATCH (b)-[:BINDING_OF]->(a:Attribute) "
            "RETURN e.id AS unit, b.id AS id, b.tag_id AS tag, "
            "a.id AS attribute_id, a.name AS attribute_name"
        ):
            self.units[r["unit"]].bindings.append(
                _Binding(
                    r["id"],
                    r["tag"],
                    r["attribute_id"] or "",
                    r["attribute_name"] or "",
                )
            )
            self.units_by_tag[r["tag"]].add(r["unit"])


def plan_commit(
    read: Read, facility_id: str, facility_name: str, instances: list[Any]
) -> Plan:
    """What committing `instances` would do to the graph `read` queries."""
    return _Planner(_Graph(read), facility_id, facility_name).run(instances)


def apply_commit(db: lb.Database, plan: Plan) -> None:
    """Run the plan's writes in one transaction. Raises RuntimeError, with the
    graph as it was, if any of them fails.

    On its own connection: a transaction takes in every statement on its
    connection, so another thread's write would be undone with it.
    """
    if not plan.writes:
        return
    conn = lb.Connection(db)
    try:
        conn.execute("BEGIN TRANSACTION")
        for cypher, parameters in plan.writes:
            conn.execute(cypher, parameters)
        conn.execute("COMMIT")
    except Exception as e:
        raise RuntimeError(f"Commit failed, so nothing was saved: {e}") from e
    finally:
        # Closing also rolls back a transaction that is still open.
        conn.close()


class _Planner:
    def __init__(self, graph: _Graph, facility_id: str, facility_name: str):
        self.graph = graph
        self.facility_id = facility_id
        self.facility_name = facility_name
        # Nothing here yet, so there are no names to disagree with: take
        # discovery's areas and types.
        self.empty = not graph.facilities
        self.writes: list[tuple[str, dict[str, Any]]] = []
        self.problems: list[str] = []

    def run(self, instances: list[Any]) -> Plan:
        if self.graph.facilities and self.facility_id not in self.graph.facilities:
            held = ", ".join(self.graph.facilities)
            self.problems.append(
                f"the graph holds facility {held}, not {self.facility_id}: "
                "nothing was saved"
            )
            return self._plan([_entry(_name(i), None, "failed") for i in instances])
        if self.empty:
            self._write(
                "CREATE (:Facility {id: $id, name: $name, description: '', "
                "timezone: 'UTC', units_system: 'metric'})",
                id=self.facility_id,
                name=self.facility_name,
            )

        matches = [self._match(i) for i in instances]
        claims = Counter(
            m.id if isinstance(m, _Unit) else _name(i)
            for i, m in zip(instances, matches)
            if not isinstance(m, _Unclear)
        )
        units = []
        for instance, match in zip(instances, matches):
            name = _name(instance)
            unit_id = match.id if isinstance(match, _Unit) else name
            if not isinstance(match, _Unclear) and claims[unit_id] > 1:
                match = _Unclear(f"another discovered unit also matches {unit_id}")
            if isinstance(match, _Unclear):
                self.problems.append(f"{name} wasn't saved: {match}")
                units.append(_entry(name, None, "failed"))
            elif match is None:
                changes = self._save(instance, _Unit(name, name), new=True)
                units.append(_entry(name, name, "added", changes))
            else:
                changes = self._save(instance, match, new=False)
                result = "updated" if changes else "unchanged"
                units.append(_entry(name, match.id, result, changes))
        return self._plan(units)

    def _plan(self, units: list[dict]) -> Plan:
        counts = Counter(u["result"] for u in units)
        return Plan(
            {
                "seeded_count": len(units) - counts["failed"],
                "errors": counts["failed"],
                "added": counts["added"],
                "updated": counts["updated"],
                "unchanged": counts["unchanged"],
                "failed": counts["failed"],
                "units": units,
                # A type without attributes is noticed once per unit.
                "problems": list(dict.fromkeys(self.problems)),
            },
            # With no unit saved, don't leave a lone facility behind.
            self.writes if len(units) > counts["failed"] else [],
        )

    def _write(self, cypher: str, **parameters: Any) -> None:
        self.writes.append((cypher, parameters))

    def _match(self, instance: Any) -> _Unit | None | _Unclear:
        """The graph's unit for this instance, None if it's new."""
        if not isinstance(instance, dict) or not instance.get("instance_id"):
            return _Unclear("it has no instance_id")
        attributes = instance.get("attributes") or {}
        for name, info in attributes.items():
            if not isinstance(info, dict) or not isinstance(info.get("tag"), str):
                return _Unclear(f"{name} has no tag")
        found: set[str] = set()
        for info in attributes.values():
            found |= self.graph.units_by_tag.get(info["tag"], set())
        how = "its tags lead to"
        if not found:
            name = instance["instance_id"]
            found = {u.id for u in self.graph.units.values() if name in (u.id, u.name)}
            how = "its name fits"
        if len(found) > 1:
            return _Unclear(f"{how} {' and '.join(sorted(found))}")
        return self.graph.units[found.pop()] if found else None

    def _save(self, instance: dict, unit: _Unit, new: bool) -> list[str]:
        """Plan the writes for one unit, and describe them."""
        changes: list[str] = []
        if new:
            self._write(
                "CREATE (:Equipment {id: $id, name: $id, description: '', "
                "commissioned: date('2000-01-01'), notes: ''})",
                id=unit.id,
            )
        self._save_area(instance, unit, changes)
        types = self._save_type(instance, unit, changes)
        self._save_bindings(instance, unit, types, changes)
        return changes

    def _save_area(self, instance: dict, unit: _Unit, changes: list[str]) -> None:
        area = instance.get("area_id") or ""
        if unit.areas:
            # Discovery guesses the area from the unit's name. Keep the graph's.
            if area in self.graph.areas and area not in unit.areas:
                self.problems.append(
                    f"{instance['instance_id']}: kept area {unit.areas[0]}; "
                    f"discovery says {area}"
                )
            return
        if area and area not in self.graph.areas and self.empty:
            self._write(
                "CREATE (:ProcessArea {id: $id, name: $name, description: '', "
                "specialist_prompt: ''})",
                id=area,
                name=instance.get("process_area") or area,
            )
            self._write(
                "MATCH (f:Facility {id: $facility}), (a:ProcessArea {id: $id}) "
                "CREATE (f)-[:CONTAINS_AREA]->(a)",
                facility=self.facility_id,
                id=area,
            )
            self.graph.areas.add(area)
        if area not in self.graph.areas:
            self.problems.append(
                f"{instance['instance_id']} has no area: "
                f"'{area}' isn't in the graph"
            )
            return
        self._write(
            "MATCH (a:ProcessArea {id: $area}), (e:Equipment {id: $unit}) "
            "CREATE (a)-[:CONTAINS_EQUIPMENT]->(e)",
            area=area,
            unit=unit.id,
        )
        changes.append(f"area: {area}")

    def _save_type(self, instance: dict, unit: _Unit, changes: list[str]) -> list[str]:
        """The unit's types once the commit is done."""
        name = instance["instance_id"]
        wanted = instance.get("ladybug_type_id") or ""
        if unit.types == [wanted]:
            return unit.types
        if wanted and wanted not in self.graph.types and self.empty:
            self._write(
                "CREATE (:EquipmentType {id: $id, name: $name, description: ''})",
                id=wanted,
                name=instance.get("equipment_type") or wanted,
            )
            self.graph.types[wanted] = {}

        if unit.types and not instance.get("type_confirmed"):
            # A type sets normal ranges and alarm severities, and discovery
            # guesses it from a topic. Only an operator's word replaces it.
            if wanted:
                self.problems.append(
                    f"{name}: kept type {', '.join(unit.types)}; "
                    f"discovery says {wanted}"
                )
            return unit.types
        if wanted not in self.graph.types:
            kept = f"kept type {', '.join(unit.types)}" if unit.types else "has no type"
            self.problems.append(f"{name}: {kept}: '{wanted}' isn't in the graph")
            return unit.types
        if unit.types:
            self._write(
                "MATCH (:Equipment {id: $unit})-[r:IS_TYPE]->(:EquipmentType) DELETE r",
                unit=unit.id,
            )
            changes.append(f"type: {', '.join(unit.types)} -> {wanted}")
        else:
            changes.append(f"type: {wanted}")
        self._write(
            "MATCH (e:Equipment {id: $unit}), (t:EquipmentType {id: $type}) "
            "CREATE (e)-[:IS_TYPE]->(t)",
            unit=unit.id,
            type=wanted,
        )
        return [wanted]

    def _save_bindings(
        self, instance: dict, unit: _Unit, types: list[str], changes: list[str]
    ) -> None:
        defined: dict[str, str] = {}
        for type_id in types:
            defined |= self.graph.types[type_id]
            if not self.graph.types[type_id]:
                self.problems.append(
                    f"type {type_id} has no attributes or fault modes, so its "
                    "units have no normal ranges or alarm severities"
                )

        attributes = instance.get("attributes") or {}
        by_tag = {b.tag: b for b in unit.bindings}
        retyped = types != unit.types
        done: set[str] = set()

        # Tags the graph already has come first: they say which binding is whose.
        for name, info in sorted(
            attributes.items(), key=lambda item: item[1]["tag"] not in by_tag
        ):
            tag = info["tag"]
            attribute_id = _find(name, defined)
            binding = by_tag.get(tag) or self._binding_for(
                unit, name, attribute_id, defined
            )
            binding_id = binding.id if binding else _binding_id(unit.id, name)
            if binding_id in done:
                self.problems.append(
                    f"{instance['instance_id']}: {name} ({tag}) wasn't saved, "
                    "because another tag already gives that attribute"
                )
                continue
            done.add(binding_id)

            if binding is None:
                self._write(
                    "CREATE (:TagBinding {id: $id, tag_id: $tag, "
                    "confidence: $confidence, notes: ''})",
                    id=binding_id,
                    tag=tag,
                    confidence=instance.get("confidence_level") or "suspect",
                )
                self._link(unit.id, binding_id, attribute_id)
                changes.append(f"{name}: tag {tag}")
            else:
                if binding.tag != tag:
                    self._write(
                        "MATCH (b:TagBinding {id: $id}) "
                        "SET b.tag_id = $tag, b.confidence = $confidence",
                        id=binding_id,
                        tag=tag,
                        confidence=instance.get("confidence_level") or "suspect",
                    )
                    changes.append(f"{name}: tag {binding.tag} -> {tag}")
                # The graph's own name for it may fit where discovery's doesn't.
                attribute_id = attribute_id or _find(binding.attribute_name, defined)
                if retyped or not binding.attribute_id:
                    if attribute_id != binding.attribute_id:
                        self._relink(unit.id, binding_id, attribute_id)
                        if attribute_id and not retyped:
                            changes.append(f"{name}: attribute {attribute_id}")
                else:
                    if attribute_id and attribute_id != binding.attribute_id:
                        self.problems.append(
                            f"{instance['instance_id']}: kept {tag} as "
                            f"{binding.attribute_name}; discovery says {name}"
                        )
                    attribute_id = binding.attribute_id
            if defined and not attribute_id:
                self.problems.append(
                    f"{instance['instance_id']}: {', '.join(types)} has no "
                    f"attribute {name}, so {tag} isn't linked to one"
                )

        if retyped:
            # Bindings discovery didn't see follow the new type too.
            for binding in unit.bindings:
                if binding.id in done:
                    continue
                attribute_id = _find(binding.attribute_name, defined)
                if attribute_id != binding.attribute_id:
                    self._relink(unit.id, binding.id, attribute_id)
                if defined and not attribute_id:
                    self.problems.append(
                        f"{instance['instance_id']}: {', '.join(types)} has no "
                        f"attribute {binding.attribute_name}, so {binding.tag} "
                        "isn't linked to one"
                    )

    @staticmethod
    def _binding_for(
        unit: _Unit, name: str, attribute_id: str, defined: dict[str, str]
    ) -> _Binding | None:
        """The unit's binding for an attribute whose tag is new to the graph."""
        for binding in unit.bindings:
            if binding.id == _binding_id(unit.id, name):
                return binding
            if attribute_id and attribute_id in (
                binding.attribute_id,
                # The same attribute under the unit's old type.
                _find(binding.attribute_name, defined),
            ):
                return binding
        return None

    def _link(self, unit_id: str, binding_id: str, attribute_id: str) -> None:
        self._write(
            "MATCH (e:Equipment {id: $unit}), (b:TagBinding {id: $id}) "
            "CREATE (e)-[:BINDS_ATTRIBUTE {attribute_id: $attribute}]->(b)",
            unit=unit_id,
            id=binding_id,
            attribute=attribute_id,
        )
        if attribute_id:
            self._write(
                "MATCH (b:TagBinding {id: $id}), (a:Attribute {id: $attribute}) "
                "CREATE (b)-[:BINDING_OF]->(a)",
                id=binding_id,
                attribute=attribute_id,
            )

    def _relink(self, unit_id: str, binding_id: str, attribute_id: str) -> None:
        self._write(
            "MATCH (:Equipment)-[r:BINDS_ATTRIBUTE]->(:TagBinding {id: $id}) DELETE r",
            id=binding_id,
        )
        self._write(
            "MATCH (:TagBinding {id: $id})-[r:BINDING_OF]->(:Attribute) DELETE r",
            id=binding_id,
        )
        self._link(unit_id, binding_id, attribute_id)


def _name(instance: Any) -> str:
    if isinstance(instance, dict) and instance.get("instance_id"):
        return str(instance["instance_id"])
    return "(no instance_id)"


def _entry(
    name: str, equipment_id: str | None, result: str, changes: list[str] | None = None
) -> dict:
    return {
        "instance_id": name,
        "equipment_id": equipment_id,
        "result": result,
        "changes": changes or [],
    }


def _binding_id(unit_id: str, attribute: str) -> str:
    safe = attribute.replace("/", "_").replace(" ", "_").replace("'", "")
    return f"topo_{unit_id}_{safe}"
