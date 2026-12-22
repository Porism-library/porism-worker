"""Writing a survey into the catalog's record of the volume.

The record keeps what people wrote: an entry that already exists keeps its status, note,
issue and editions, and a field a person set is not overwritten; a disagreement is
reported for the reviewer instead.  New entries come in as `wanted`, which is what makes
the catalog queue a job for each once the survey is merged.
"""
from __future__ import annotations

import io

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString as Q

from theon.checks import page_range

FIELDS = ("kind", "number", "title", "authors", "pages")


def yaml() -> YAML:
    """Round-trip YAML in the catalog's own style, so a diff shows only what changed."""
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def dumps(data) -> str:
    out = io.StringIO()
    yaml().dump(data, out)
    return out.getvalue()


def merge_contents(record: dict, survey: dict, issue: int | None) -> list[str]:
    """Update `record` in place.  Returns notes on disagreements for the pull request."""
    notes: list[str] = []
    old = {str(e["id"]): e for e in (record.get("contents") or [])}
    new = CommentedSeq()
    used: set[str] = set()
    for s in survey["contents"]:
        eid = str(s["id"])
        used.add(eid)
        # The catalog refuses a record whose pages are not a range ("unnumbered", for a
        # divisional title); such an entry simply has none.
        s = {**s, "pages": page_range(s.get("pages"))}
        if eid in old:
            e = old[eid]
            for f in FIELDS:
                sv = s.get(f)
                if sv in (None, "", []):
                    continue
                if e.get(f) in (None, "", []):
                    e[f] = sv
                elif str(e.get(f)) != str(sv):
                    notes.append(f"`{eid}`: the record has {f} {e.get(f)!r}, the survey found {sv!r}; kept the record's")
            new.append(e)
        else:
            e = CommentedMap()
            e["id"] = eid
            e["kind"] = s["kind"]
            if s.get("number"):
                e["number"] = Q(str(s["number"]))
            e["title"] = s["title"]
            if s.get("authors"):
                e["authors"] = list(s["authors"])
            if s.get("pages"):
                e["pages"] = Q(str(s["pages"]))
            e["status"] = "wanted"
            new.append(e)
    for eid, e in old.items():
        if eid not in used:
            notes.append(f"`{eid}` was in the record but not in the survey; kept it at the end")
            new.append(e)
    record["contents"] = new
    survey_field = CommentedMap()
    survey_field["done"] = True
    if issue is not None:
        survey_field["issue"] = issue
    survey_field.fa.set_flow_style()
    record["survey"] = survey_field
    return notes


def record_scan(record: dict, provider: str, provider_id: str, sha256: str, pages: int) -> None:
    """Pin the scan the survey used: its sha256 and page count, and that it passed the gate."""
    for s in record.get("scans") or []:
        if s.get("provider") == provider and str(s.get("provider_id")) == provider_id:
            s["sha256"] = sha256
            s["pages"] = pages
            q = s.get("quality") or CommentedMap()
            q["gate"] = "pass"
            if isinstance(q, CommentedMap):
                q.fa.set_flow_style()
            s["quality"] = q
