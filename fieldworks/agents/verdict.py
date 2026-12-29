"""Verdict blocks — the agent layer's output contract (spec Part III, Verdict Blocks).

Every Specialist (and the Historian) ends its response with a FINDINGS block;
Cascade opens an overview with a SUMMARY block. The blocks carry the status
the rest of the system acts on: equipment and area status, incident records,
graph incidents, and cross-plant answers (Part V).

The templates the prompts embed and the one parser for them live together
here, so they can't drift apart (waterworks-ai gh-25: five hand-written
parsers had). Pure text, no dependencies, no model provider.

Host behavior stays in the host: detecting a block while a response streams
(call parse(text, final=False) on the text so far), and the follow-up call
that obtains a missing FINDINGS block.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal, TypedDict

# Ordered least to most severe.
STATUSES: tuple[str, ...] = ("Normal", "Anomaly Detected", "Fault Detected")

FINDINGS_BLOCK = """FINDINGS:
Status: Normal | Anomaly Detected | Fault Detected
Confidence: 0.0–1.0
Affected units: none | names, separated by commas
Key observations:
- [bullet points]"""

SUMMARY_BLOCK = """SUMMARY:
Status: Normal | Anomaly Detected | Fault Detected
Overview: [one or two plain-language sentences]
Key points:
- [bullet points — omit the list entirely if there is nothing notable]"""

# "Only feel its effects" is looser than the spec, which counts any unit whose
# own readings are abnormal. Test before rewording it: the spec's definition here
# made models list units with one old signal, and dropping the phrase made more
# of them call a silent unit a fault (#73). The notes beside the question and the
# readings carry the rule instead.
FINDINGS_INSTRUCTION = f"""── Output format ──────────────────────────────────────────────────────────────
Write your analysis first. The block below is a short closing summary, not
the analysis:
Status is exactly one of the three values, with nothing after it.
Affected units names the units that the anomaly or fault is on, not units that
are healthy or only feel its effects. It is "none" if Status is Normal.
Key observations are 3–5 one-line bullets, with no sub-bullets.

End your response with this block exactly:
{FINDINGS_BLOCK}"""

SUMMARY_INSTRUCTION = f"""── Synthesis output format ────────────────────────────────────────────────────
START every status overview with this block, before any detailed breakdown —
the findings are already in front of you, so lead with the conclusion:
{SUMMARY_BLOCK}

Status is exactly one of the three values, with nothing after it: the single
most severe status among everything covered.
Key points are 3–5 one-line bullets, with no sub-bullets.
Detailed reasoning, tables and recommendations belong after this block, never
before it or inside it — it must not be pushed to the end, where a response
length limit could cut it off.

Omit this block for a conversational follow-up that is not a fresh status
overview."""


FOLLOW_UP_INSTRUCTION = """── Follow-up turn ─────────────────────────────────────────────────────────────
The operator is asking a follow-up question. Answer that question directly and
briefly, checking current readings when it depends on them. Do not repeat the
earlier diagnosis.

End or open this answer with a FINDINGS or SUMMARY block only if:
- what you find changes the status last reported in this conversation, better
  or worse, or
- the operator asks for a new diagnosis or overview.
Otherwise write no block. This takes precedence over any instruction above that
asks for a block on every response."""
"""For a follow-up turn in a conversation that already has a diagnosis (spec
Part III, Follow-up turns). The host adds it after the rest of its system
prompt on those turns only, never for a Specialist dispatched to diagnose. A
turn may then carry no block: parse() returns None, and the last reported
status stands."""


class Verdict(TypedDict):
    kind: Literal["findings", "summary"]
    status: str
    """Always one of STATUSES, in its canonical spelling. A block whose status
    is anything else is not a verdict (#53)."""
    status_note: str | None
    """A qualifier the model wrote after the status ("Normal (recovered from
    an earlier fault episode)" → "recovered from an earlier fault episode"),
    or None."""
    confidence: float | None
    units: list[str] | None
    """The units the status is about, as the model wrote them, so match them
    against the topology. Empty if none are affected, which a Normal verdict
    always means. None if a FINDINGS block doesn't say, and for a SUMMARY."""
    overview: str | None
    points: list[str]
    """Top-level bullets only. Wrapped text indented under a bullet joins it;
    a nested sub-bullet stays in `block` but is not a point."""
    block: str
    """The exact substring parsed, so a reader holding the same text can
    show the rest without repeating the block."""


def is_known_status(status: str) -> bool:
    return status in STATUSES


def most_severe_status(statuses: Iterable[str]) -> str:
    """The most severe of the given statuses, by STATUSES order.

    An unrecognized status — including an agent or plant with no verdict —
    is unknown, and unknown ranks at least "Anomaly Detected": it is never
    quietly Normal. An empty input is Normal.
    """
    worst = 0
    floor = STATUSES.index("Anomaly Detected")
    for status in statuses:
        rank = STATUSES.index(status) if status in STATUSES else floor
        worst = max(worst, rank)
    return STATUSES[worst]


# Labels as models actually write them: optionally bolded ("**Status:**"),
# any case, the header perhaps a markdown heading, and a stray blank line
# before a field or the bullet list.
_B = r"\**"  # optional markdown bold around a label


def _label(name: str) -> str:
    return rf"^[ \t]*{_B}{name}{_B}:{_B}[ \t]*"


_HEADING = r"(?:#{1,6}[ \t]+)?"
_HEADER = re.compile(
    rf"^[ \t]*{_HEADING}{_B}(FINDINGS|SUMMARY){_B}:{_B}[ \t]*$", re.I | re.M
)
_STATUS = re.compile(_label("Status") + r"(.+)$", re.I | re.M)
_CONFIDENCE = re.compile(_label("Confidence") + r"([0-9]*\.?[0-9]+)", re.I | re.M)
_UNITS = re.compile(_label("Affected units") + r"(.*)$", re.I | re.M)
_OVERVIEW = re.compile(_label("Overview") + r"(.+)$", re.I | re.M)
_POINTS = re.compile(_label(r"Key (?:points|observations)") + r"$", re.I | re.M)
_BULLET = re.compile(r"^[ \t]*[-*•][ \t]+(.+)$")
# The fields that may follow a blank line, per kind of block.
_OWN_FIELDS = {
    "findings": {"status": _STATUS, "confidence": _CONFIDENCE, "units": _UNITS},
    "summary": {"status": _STATUS, "overview": _OVERVIEW},
}


_STATUS_VALUE = re.compile(
    r"(" + "|".join(re.escape(s) for s in STATUSES) + r")\b(.*)", re.I | re.S
)
_NOTE_EDGES = " \t.,;:—–-()[]"


def _status(raw: str) -> tuple[str, str | None] | None:
    """(canonical status, qualifier or None), or None for an unknown status.

    The status is the value's leading word(s), case-insensitive and ignoring
    markdown bold; whatever follows it is a qualifier, not part of it."""
    m = _STATUS_VALUE.fullmatch(raw.replace("**", "").strip())
    if not m:
        return None
    canonical = next(s for s in STATUSES if s.lower() == m.group(1).lower())
    note = m.group(2).strip(_NOTE_EDGES)
    return canonical, note or None


def _units(raw: str) -> list[str]:
    """The names in an Affected units line, without markdown, the template's
    brackets or a remark in parentheses."""
    plain = re.sub(r"\([^)]*\)|[*`\[\]]", "", raw)
    names = (name.strip(" \t.") for name in re.split(r"[,;]", plain))
    return list(dict.fromkeys(n for n in names if n and n.lower() != "none"))


def parse(text: str, final: bool = True) -> Verdict | None:
    """The last complete FINDINGS or SUMMARY block in `text`, or None.

    While a response is still streaming (final=False) a block only counts
    once a complete line after it closes it (a blank line, or a line that is
    neither a field nor a bullet), so a half-written bullet list isn't
    reported; the end of the streamed text never closes a block. At the end
    of the response (final=True) the end of the text closes it too. The
    returned "block" is the exact substring parsed, so a reader holding the
    same text can show the rest without it.
    """
    text = text.replace("\r\n", "\n")
    for header in reversed(list(_HEADER.finditer(text))):
        verdict = _parse_block(text, header, final)
        if verdict is not None:
            return verdict
    return None


def _parse_block(text: str, header: re.Match, final: bool) -> Verdict | None:
    kind = header.group(1).lower()
    lines = text[header.end() :].split("\n")[1:]
    if not final:
        # Mid-stream the last line is still being written (empty when a
        # chunk ends at a newline): only complete lines can close a block.
        lines = lines[:-1]
    fields: dict[str, str] = {}
    points: list[str] = []
    in_points = False
    list_indent: int | None = None  # the first bullet's indent
    in_nested = False  # the last list line was a nested sub-bullet
    consumed = 0  # lines belonging to the block
    closed = False
    for i, line in enumerate(lines):
        if not line.strip():
            # One blank line may sit before the bullet list, and before a field
            # that the block doesn't have yet (#74).
            before_list = not points and not in_points
            if before_list and i + 1 == len(lines) and not final:
                break  # the line that decides hasn't arrived yet
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if before_list and (
                _POINTS.match(nxt)
                or any(
                    field.match(nxt)
                    for name, field in _OWN_FIELDS[kind].items()
                    if name not in fields
                )
            ):
                consumed = i + 1
                continue
            closed = True
            break
        if in_points:
            bullet = _BULLET.match(line)
            indent = len(line) - len(line.lstrip(" \t"))
            if points and indent > list_indent:
                # Indented under a bullet: a nested sub-bullet stays in the
                # block but isn't a point; wrapped text joins its bullet.
                if bullet:
                    in_nested = True
                elif not in_nested:
                    points[-1] += " " + line.strip()
            elif bullet:
                if list_indent is None:
                    list_indent = indent
                in_nested = False
                points.append(bullet.group(1).strip())
            else:
                closed = True
                break
        elif m := _STATUS.match(line):
            fields["status"] = m.group(1)
        elif m := _CONFIDENCE.match(line):
            fields["confidence"] = m.group(1)
        elif kind == "findings" and (m := _UNITS.match(line)):
            fields["units"] = m.group(1)
        elif m := _OVERVIEW.match(line):
            fields["overview"] = m.group(1).strip().strip("*").strip()
        elif _POINTS.match(line):
            in_points = True
        else:
            closed = True
            break
        consumed = i + 1

    if "status" not in fields or not (closed or final):
        return None
    status = _status(fields["status"])
    if status is None:
        return None
    if kind == "findings" and "confidence" not in fields:
        return None
    if kind == "summary" and "overview" not in fields:
        return None

    units = _units(fields["units"]) if "units" in fields else None
    if kind == "findings" and status[0] == "Normal":
        units = []

    start = header.start()
    end = header.end() + sum(len(line) + 1 for line in lines[:consumed])
    end = min(end, len(text))
    return {
        "kind": kind,
        "status": status[0],
        "status_note": status[1],
        "confidence": float(fields["confidence"]) if "confidence" in fields else None,
        "units": units,
        "overview": fields.get("overview"),
        "points": points,
        "block": text[start:end].rstrip("\n"),
    }
