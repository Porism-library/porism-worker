"""Writing a survey into the catalog's record of the volume.

The record keeps what people wrote: an entry that already exists keeps its status, note,
issue and editions, and a field a person set is not overwritten; a disagreement is
reported for the reviewer instead.  New entries come in as `wanted`, which is what makes
the catalog queue a job for each once the survey is merged.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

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


# A key, or an item of a list, whose value opens with a single quotation mark.
_SINGLE = re.compile(r"^((?:[ ]*- )?[ ]*)((?:[\w-]+:[ ]+)?)'")


def double_apostrophes(text: str) -> str | None:
    """YAML with the apostrophes inside single-quoted strings doubled, as YAML wants them.

    Agents put LaTeX in single quotes, as they are told to, and then write a prime as it is:
    'the coefficients $\\alpha'_{\\gamma'}$'.  A string with an apostrophe that has no partner was
    not written by that rule, so all of its apostrophes are doubled ('$f''$ and $g'$' means a
    double prime).  '$f''$' alone could be a double prime, or a prime written by the rule: None
    then, since a guess could put a wrong formula into a book.  Between letters (it''s) it is an
    apostrophe.  For text that does not parse only: a string is taken to run to the next line that
    is not indented more than its key."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        m = _SINGLE.match(lines[i])
        if not m or not (m[2] or "- " in m[1]):
            out.append(lines[i])
            i += 1
            continue
        indent, end = len(m[1]) if m[2] else m[1].index("-"), i + 1
        while end < len(lines) and lines[end].strip() and len(lines[end]) - len(lines[end].lstrip(" ")) > indent:
            end += 1
        value = "\n".join(lines[i:end])[m.end():]
        body = re.fullmatch(r"(.*)'(\s*(?:\s#[^']*)?)", value, re.S)
        if body and any(len(run) % 2 for run in re.findall("'+", body[1])):
            value = body[1].replace("'", "''") + "'" + body[2]
        elif body and "''" in re.sub(r"(?<=[^\W\d_])''(?=[^\W\d_])", "", body[1]):
            return None
        out.append(lines[i][:m.end()] + value)
        i = end
    return "\n".join(out)


# A key, or an item of a list, and what stands after it on the line.
_VALUE = re.compile(r"^([ ]*(?:- +)*)((?:[\w-]+:[ ]+)?)(\S.*)$")
_BLOCK = re.compile(r"[|>]([+-]?)\s*(?:\s#.*)?$")
_TEXT_AFTER = re.compile(r'"(?:[^"\\]|\\.)*"\s*[^\s#].*$')


def mend_strings(text: str) -> str | None:
    """YAML with two slips of agents mended, and the LaTeX in its double quotes (`quote_latex`).

    A block (`transcribed: |-`) whose first line is indented more than a later one, as a quoted
    piece of source often is, gets the indentation it has as a number (`|2-`).  A double-quoted
    string on one line with more text after its closing mark ("five circles" (Figure 2: ...)) becomes a block
    that holds the line as it was written.  None when there is neither.  For text that does not
    parse only.  A string with a doubled backslash is left alone, since it could mean one or two; so is
    one in single quotes, where the "closing" mark may be a prime (`double_apostrophes`)."""
    from theon.jobs.survey import quote_latex
    lines, out, plain, i, changed = text.split("\n"), [], [], 0, False

    def flush() -> None:
        # The LaTeX of a block is already as it should be: only what stands between blocks is quoted.
        if plain:
            out.append(quote_latex("\n".join(plain))[0])
            plain.clear()

    def depth(line: str) -> int:
        return len(line) - len(line.lstrip(" "))

    while i < len(lines):
        m = _VALUE.match(lines[i])
        if not m or not (m[2] or "- " in m[1]):
            plain.append(lines[i])
            i += 1
            continue
        # What belongs to the value is indented more than its key, or than the dash of its item.
        indent, end = len(m[1]) if m[2] else m[1].rindex("-"), i + 1
        while end < len(lines) and (not lines[end].strip() or depth(lines[end]) > indent):
            end += 1
        block, body = _BLOCK.match(m[3]), [depth(x) for x in lines[i + 1:end] if x.strip()]
        if block:
            head = lines[i]
            if body and min(body) < body[0]:
                at = len(m[1]) + len(m[2]) + 1
                head = head[:at] + str(min(9, min(body) - indent)) + head[at:]
                changed = True
            flush()
            out += [head, *lines[i + 1:end]]
            i = end
            continue
        if not body and _TEXT_AFTER.match(m[3]) and "\\\\" not in m[3] and '\\"' not in m[3]:
            flush()
            out += [f"{m[1]}{m[2]}|-", " " * (indent + 2) + m[3].rstrip()]
            changed = True
        else:
            plain.append(lines[i])
        i += 1
    flush()
    return "\n".join(out) if changed else None


def parse_written(text: str) -> tuple[object, str]:
    """The data in YAML that an agent wrote, and the text it was read from: when the text does
    not parse, it is tried again with its strings mended.  Raises the first error if that fails."""
    from theon.jobs.survey import quote_latex
    try:
        return yaml().load(text), text
    except Exception:  # noqa: BLE001  (ruamel's YAMLError and its scanner errors)
        doubled = double_apostrophes(text)
        for mended in (quote_latex(doubled)[0] if doubled is not None else None, mend_strings(text),
                       mend_strings(doubled) if doubled is not None else None):
            if mended is None:
                continue
            try:
                return yaml().load(mended), mended
            except Exception:  # noqa: BLE001
                pass
        raise


def load_written(path: Path):
    """The data in a YAML file that an agent wrote, mended in place when only the form of its strings is wrong."""
    text = path.read_text()
    data, used = parse_written(text)
    if used != text:
        print(f"{path.name}: mended the form of its strings")
        path.write_text(used)
    return data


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
