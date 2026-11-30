"""Case file: the detective's external memory (prototype-221B.md §13, Phase A base).

A case too large for one context window is worked the way investigators work a
file. The originals stay untouched under ``sources/`` and are split into
segments that are reviewed one at a time. What the detective learns goes into
``casefile/``:

- ``sources.json``  manifest: every source with its hash, and its segments
- ``evidence.jsonl`` evidence records, each checked against its source by code
  and given a location (file + lines, or table + row)
- ``ledger.jsonl``  which segments have been reviewed
- ``memos.jsonl``   working notes: people, contradictions, hypotheses, open questions
- ``derived/``      results the detective computed from the sources: each script is kept
  with what it printed, and the gate runs it again to see that it prints the same

Reasoning then runs on the case file instead of the raw sources, and a fresh
session can pick the work up from ``b221 status``.
"""

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import Iterator, Literal

try:
    import fcntl
except ImportError:  # Windows: no advisory locks, so two sessions must not write one case file at the same time
    fcntl = None

from pydantic import Field, ValidationError

from .checks import Report, answer_space, check_answer, check_hypotheses, fragments, normalize
from .schema import Challenge, Hypothesis, Reliability, _Strict

SEG_WORDS = 700  # a text segment closes once it holds this many words
SEG_ROWS = 200
TEXT_SUFFIXES = {".txt", ".md"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}  # maps, photos, scans: the detective looks at them; code cannot check what it reports
DERIVE_SECONDS = 120  # a script that needs longer is doing too much in one go
DERIVE_LINES = 400  # a result is a summary to quote from, not a copy of the table


class Item(_Strict):
    """One piece of evidence as the detective submits it; code adds the ID and the location."""

    kind: Literal["claim", "record", "observation", "derived", "visual", "common_knowledge"] = Field(
        description="claim: something a person asserts (may be false). record: a system-logged row (call, badge, payment). "
        "observation: what an investigator or report found. derived: a result your script computed (segment is a "
        "D-number from `b221 derive`). visual: what you see in an image source (map, photo). "
        "common_knowledge: a general fact not in the sources")
    quote: str | None = Field(None, description="Text sources and derived results: verbatim excerpt from the segment "
                              "('...' joins fragments). visual: what the image shows, in your words. "
                              "common_knowledge: the general fact. Leave empty for table rows")
    row: int | None = Field(None, description="Table sources: the row number shown by `b221 read`")
    fields: dict[str, str] = Field(default_factory=dict, description="Table sources: the cells you rely on, column -> value as shown")
    speaker: str | None = Field(None, description="Who asserts it — required for claims")
    people: list[str] = Field(default_factory=list, description="Names this evidence is about; use one spelling per person")
    time: str | None = Field(None, description="When it happened, as the source says it")
    when: str | None = Field(None, pattern=r"^(\d{4}-\d{2}-\d{2} )?\d{2}:\d{2}$",
                             description="The same moment normalised to 'YYYY-MM-DD HH:MM' or 'HH:MM', if the source is that precise")
    reliability: Reliability
    shows: str = Field(description="What this evidence tells us")
    does_not_show: str = Field(description="What it does NOT establish — guards against over-reading")
    anomaly: bool = Field(False, description="A surprising fact that ordinary events don't explain")


class Record(Item):
    id: str = Field(pattern=r"^E\d+$")
    source: str | None = None
    segment: str | None = None
    lines: tuple[int, int] | None = None


class Batch(_Strict):
    """What `b221 record` takes: the evidence found in one segment."""

    segment: str | None = Field(None, description="The segment reviewed; omit only for a batch of common_knowledge items")
    evidence: list[Item] = Field(default_factory=list)
    note: str = Field("", description="One line on what the segment contained; required when it yields no evidence")


class MemoIn(_Strict):
    kind: Literal["person", "contradiction", "hypothesis", "question", "todo", "summary"]
    subject: str | None = Field(None, description="Person or topic this memo is about")
    text: str
    evidence: list[str] = Field(default_factory=list, description="Evidence IDs the memo rests on")
    resolves: list[str] = Field(default_factory=list, description="IDs of earlier question/todo memos this one settles")


class Memo(MemoIn):
    id: str = Field(pattern=r"^M\d+$")


class Step(_Strict):
    id: str = Field(pattern=r"^S\d+$")
    kind: Literal["fact", "inference", "assumption"] = Field(
        description="fact: read directly off evidence. inference: follows from evidence and earlier steps. "
        "assumption: not established by any evidence")
    claim: str
    evidence: list[str] = Field(default_factory=list, description="Evidence IDs this step rests on")
    steps: list[str] = Field(default_factory=list, description="Earlier step IDs this step builds on")


class FileVerdict(_Strict):
    case_id: str
    method: Literal["casefile"]
    answer: str = Field(pattern=r"^([a-z]|insufficient)$")
    confidence: float = Field(ge=0, le=1)
    steps: list[Step] = Field(min_length=1, description="The chain of reasoning; the last step states the conclusion")
    key_evidence: list[str] = Field(min_length=1, max_length=5, description="Evidence IDs the conclusion depends on most")
    candidates: dict[str, str] = Field(default_factory=dict, description="Open cases only (no options given): your own "
                                       "candidate answers, letter -> name exactly as the sources spell it. "
                                       "answer and hypotheses then refer to these letters")
    hypotheses: list[Hypothesis]
    challenges: list[Challenge] = Field(default_factory=list, description="Legacy: leave empty")
    speculation: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)


# ---- sources ---------------------------------------------------------------

def _dir(case_dir: Path) -> Path:
    return case_dir / "casefile"


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append(path: Path, entries: list[dict]) -> None:
    with path.open("a", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _locked(cf_dir: Path) -> Iterator[None]:
    """Hold the case file for one write, so that sessions sharing it never hand out the same ID twice."""
    with (cf_dir / ".lock").open("w") as f:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def text_lines(path: Path) -> list[tuple[int, str]]:
    return list(enumerate(path.read_text(encoding="utf-8").splitlines(), start=1))


def _open_table(path: Path):
    return path.open(newline="", encoding="utf-8")


def _cells(f) -> Iterator[list[str]]:
    """The non-blank rows of an open CSV file, from where it stands.

    Lines are pulled with readline, one row at a time, so `f.tell()` between two rows is where the next one
    starts and a later reader can seek straight to it.
    """
    return (cells for cells in csv.reader(iter(f.readline, "")) if cells)


def _row(columns: list[str], cells: list[str]) -> dict:
    """A row as csv.DictReader builds it: short rows are padded with None, surplus cells go under the key None."""
    row = dict(zip(columns, cells))
    if len(cells) > len(columns):
        row[None] = cells[len(columns):]
    return row | dict.fromkeys(columns[len(cells):])


def table_rows(path: Path) -> tuple[list[str], list[dict]]:
    """A whole table in memory. Fine for scoring; the case file itself reads tables one segment at a time."""
    with _open_table(path) as f:
        rows = _cells(f)
        columns = next(rows, [])
        return columns, [_row(columns, cells) for cells in rows]


def _index_table(path: Path) -> tuple[list[str], int, list[int]]:
    """Columns, row count, and the file position at which every SEG_ROWS-th row starts."""
    with _open_table(path) as f:
        rows = _cells(f)
        columns = next(rows, [])
        offsets, n = [], 0
        while True:
            mark = f.tell() if n % SEG_ROWS == 0 else None
            if next(rows, None) is None:
                return columns, n, offsets
            if mark is not None:
                offsets.append(mark)
            n += 1


def _scan(case_dir: Path) -> dict:
    """Describe sources/ as it is now: one entry per file, plus its segments."""
    root = case_dir / "sources"
    sources, segments = [], []
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.name.startswith(".")):
        rel = path.relative_to(root)
        sid = "-".join(rel.with_suffix("").parts)
        entry = {"id": sid, "path": str(rel), "sha256": _sha256(path)}
        bounds, offsets = [], []
        if path.suffix in TEXT_SUFFIXES:
            lines = text_lines(path)
            entry |= {"kind": "text", "units": len(lines)}
            start, words = 1, 0
            for no, text in lines:
                words += len(text.split())
                if words >= SEG_WORDS:
                    bounds.append((start, no))
                    start, words = no + 1, 0
            if start <= len(lines):
                bounds.append((start, len(lines)))
        elif path.suffix == ".csv":
            columns, count, offsets = _index_table(path)
            entry |= {"kind": "table", "units": count, "columns": columns}
            bounds = [(a, min(a + SEG_ROWS - 1, count)) for a in range(1, count + 1, SEG_ROWS)]
        elif path.suffix.lower() in IMAGE_SUFFIXES:
            entry |= {"kind": "image", "units": 1}
            bounds = [(1, 1)]
        else:
            raise ValueError(f"sources/{rel}: unsupported format {path.suffix!r} (text: .txt .md, table: .csv, image: .jpg .png)")
        sources.append(entry)
        for i, (a, b) in enumerate(bounds, start=1):
            # A table segment remembers where it starts in the file, so reading it does not parse the rows before it.
            segments.append({"id": f"{sid}#{i}", "source": sid, "start": a, "end": b} | ({"offset": offsets[i - 1]} if offsets else {}))
    if len({s["id"] for s in sources}) != len(sources):
        raise ValueError("two source files map to the same ID; rename one")
    return {"sources": sources, "segments": segments}


def ingest(case_dir: Path) -> dict:
    """Build the manifest. Sources may not change once evidence has been recorded against them."""
    manifest = _scan(case_dir)
    path = _dir(case_dir) / "sources.json"
    if path.exists() and read_jsonl(_dir(case_dir) / "evidence.jsonl"):
        old = {s["id"]: s["sha256"] for s in json.loads(path.read_text(encoding="utf-8"))["sources"]}
        if old != {s["id"]: s["sha256"] for s in manifest["sources"]}:
            raise ValueError("sources changed after evidence was recorded; start a new case folder instead")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


class CaseFile:
    """A case file on disk. Sources never change after ingest, so what is read from them is kept for the object's life."""

    def __init__(self, case_dir: Path):
        self.case_dir = case_dir
        self.dir = _dir(case_dir)
        manifest = json.loads((self.dir / "sources.json").read_text(encoding="utf-8"))
        self.sources = {s["id"]: s for s in manifest["sources"]}
        self.segments = {s["id"]: s for s in manifest["segments"]}
        # A computed result is read, quoted and located like a one-segment document that lives in the case file.
        self.derived = {d["id"]: d for d in read_jsonl(self.dir / "derived.jsonl")}
        for d in self.derived.values():
            self.sources[d["id"]] = {"id": d["id"], "path": f"derived/{d['id']}.txt", "kind": "derived", "units": d["lines"], "sha256": d["output_sha256"]}
            self.segments[d["id"]] = {"id": d["id"], "source": d["id"], "start": 1, "end": d["lines"]}
        self.by_source: dict[str, list[dict]] = {sid: [] for sid in self.sources}  # each source's segments, in order
        for seg in self.segments.values():
            self.by_source[seg["source"]].append(seg)
        self._text: dict[str, list[tuple[int, str]]] = {}
        self._rows: dict[str, list[dict]] = {}

    def rel(self, source_id: str) -> str:
        """Where a source is, relative to the case directory."""
        src = self.sources[source_id]
        return f"{'casefile' if src['kind'] == 'derived' else 'sources'}/{src['path']}"

    def path(self, source_id: str) -> Path:
        return self.case_dir / self.rel(source_id)

    def segment(self, segment_id: str) -> dict:
        try:
            return self.segments[segment_id]
        except KeyError:
            raise ValueError(f"unknown segment {segment_id!r} — see `b221 status`") from None

    def records(self) -> list[dict]:
        return read_jsonl(self.dir / "evidence.jsonl")

    def memos(self) -> list[dict]:
        return read_jsonl(self.dir / "memos.jsonl")

    def reviewed(self) -> set[str]:
        return {e["segment"] for e in read_jsonl(self.dir / "ledger.jsonl")}

    def lines(self, source_id: str, start: int, end: int) -> list[tuple[int, str]]:
        if source_id not in self._text:
            self._text[source_id] = text_lines(self.path(source_id))
        return self._text[source_id][max(start, 1) - 1:max(end, 0)]

    def rows(self, segment_id: str) -> list[dict]:
        """The rows of one table segment, read from where the segment starts in the file."""
        if segment_id not in self._rows:
            seg = self.segments[segment_id]
            with _open_table(self.path(seg["source"])) as f:
                if "offset" in seg:
                    f.seek(seg["offset"])
                    skip = 0
                else:  # manifests written before segments carried offsets: count rows from the top
                    skip = seg["start"]  # the header and the rows before this segment
                want = seg["end"] - seg["start"] + 1
                columns = self.sources[seg["source"]]["columns"]
                self._rows[segment_id] = [_row(columns, cells) for cells in islice(_cells(f), skip, skip + want)]
        return self._rows[segment_id]

    def row(self, source_id: str, n: int) -> dict | None:
        """Row n of a table (1-based, as `b221 read` shows it), or None if the table has no such row."""
        segs = self.by_source[source_id]
        i = bisect_right(segs, n, key=lambda g: g["start"]) - 1
        if i < 0 or n > segs[i]["end"]:
            return None
        rows = self.rows(segs[i]["id"])
        return rows[n - segs[i]["start"]] if n - segs[i]["start"] < len(rows) else None

    def location(self, rec: dict) -> str:
        if rec.get("source") is None:
            return "상식"
        path = self.rel(rec["source"])
        if rec.get("row") is not None:
            return f"{path} 행 {rec['row']}"
        if not rec.get("lines"):
            return path  # an image has no finer place to point at
        a, b = rec["lines"]
        return f"{path}:{a}" if a == b else f"{path}:{a}-{b}"


def locate(quote: str, lines: list[tuple[int, str]]) -> tuple[int, int] | None:
    """Line span of a quote within numbered lines, or None if it is not there verbatim."""
    hay, starts = "", []
    for no, text in lines:
        norm = normalize(text)
        if norm:
            hay += " " if hay else ""
            starts.append((len(hay), no))
            hay += norm
    frags = fragments(quote)
    if not frags:
        return None
    pos, first, last = 0, None, 0
    for frag in frags:
        idx = hay.find(frag, pos)
        if idx < 0:
            return None
        first = idx if first is None else first
        pos = idx + len(frag)
        last = pos - 1
    return tuple(max(no for start, no in starts if start <= off) for off in (first, last))


def _ground(cf: CaseFile, item: dict, source_id: str, start: int, end: int) -> tuple[dict, str | None]:
    """Check one item against its source span. Returns (location fields, error)."""
    src = cf.sources[source_id]
    if src["kind"] == "image":
        return {}, None if (item.get("quote") or "").strip() else "visual evidence needs, in quote, what the image shows"
    if src["kind"] != "table":
        if not item.get("quote"):
            return {}, "text evidence needs a quote"
        span = locate(item["quote"], cf.lines(source_id, start, end))
        if span is None:
            return {}, f"quote not found verbatim in {source_id} lines {start}-{end}: {item['quote'][:80]!r}"
        return {"lines": list(span)}, None
    row, cells = item.get("row"), item.get("fields") or {}
    if row is None or not cells:
        return {}, "table evidence needs row and fields"
    if not start <= row <= end:
        return {}, f"row {row} is outside {source_id} rows {start}-{end}"
    actual = cf.row(source_id, row)
    if actual is None:
        return {}, f"{source_id} has no row {row}"
    wrong = [f"{k}={v!r} (source has {actual.get(k)!r})" for k, v in cells.items() if (actual.get(k) or "").strip() != v.strip()]
    if wrong:
        return {}, f"{source_id} row {row} does not match: {'; '.join(wrong)}"
    return {"quote": "; ".join(f"{k}={v}" for k, v in cells.items())}, None


# ---- writing to the case file ---------------------------------------------

def record(case_dir: Path, batch_path: Path) -> tuple[list[str], list[str]]:
    """Append one segment's evidence. All-or-nothing: returns (new IDs, errors)."""
    cf = CaseFile(case_dir)
    try:
        batch = Batch.model_validate_json(batch_path.read_text(encoding="utf-8"))
    except ValidationError as e:
        return [], [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
    errors, out = [], []
    seg = cf.segments.get(batch.segment) if batch.segment else None
    if batch.segment and seg is None:
        errors.append(f"unknown segment {batch.segment!r} — see `b221 status`")
    if not batch.evidence and not batch.note:
        errors.append("a batch without evidence needs a note saying what the segment contained")
    for i, item in enumerate(batch.evidence):
        data = item.model_dump()
        where = f"evidence[{i}]"
        if item.kind == "claim" and not item.speaker:
            errors.append(f"{where}: a claim needs a speaker")
        if item.kind == "common_knowledge":
            if not item.quote:
                errors.append(f"{where}: common_knowledge needs the fact in quote")
            loc = {}
        elif seg is None:
            errors.append(f"{where}: only common_knowledge may be recorded without a segment")
            continue
        else:
            if (item.kind == "derived") != (seg["id"] in cf.derived):
                errors.append(f"{where}: kind 'derived' is for evidence quoted from a `b221 derive` result (segment D1, D2, …), and only for that")
            if (item.kind == "visual") != (cf.sources[seg["source"]]["kind"] == "image"):
                errors.append(f"{where}: kind 'visual' is for what you see in an image source, and only for that")
            loc, err = _ground(cf, data, seg["source"], seg["start"], seg["end"])
            if err:
                errors.append(f"{where}: {err}")
            loc |= {"source": seg["source"], "segment": seg["id"]}
        out.append(data | loc)
    with _locked(cf.dir):
        _append(cf.dir / "record_log.jsonl", [{"at": _now(), "segment": batch.segment, "items": len(batch.evidence), "errors": len(errors)}])
        if errors:
            return [], errors
        first = len(cf.records()) + 1
        out = [r | {"id": f"E{first + i}"} for i, r in enumerate(out)]
        _append(cf.dir / "evidence.jsonl", out)
        if seg:
            _append(cf.dir / "ledger.jsonl", [{"at": _now(), "segment": seg["id"], "evidence": [r["id"] for r in out], "note": batch.note}])
    return [r["id"] for r in out], []


def memo(case_dir: Path, memo_path: Path) -> tuple[list[str], list[str]]:
    cf = CaseFile(case_dir)
    try:
        raw = json.loads(memo_path.read_text(encoding="utf-8"))
    except ValueError as e:
        return [], [f"not valid JSON: {e}"]
    with _locked(cf.dir):
        known_e, existing = {r["id"] for r in cf.records()}, cf.memos()
        known_m, errors, out = {m["id"] for m in existing}, [], []
        for i, entry in enumerate(raw if isinstance(raw, list) else [raw]):
            try:
                m = MemoIn.model_validate(entry)
            except ValidationError as e:
                errors += [f"memo[{i}].{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
                continue
            errors += [f"memo[{i}]: unknown evidence {r!r}" for r in m.evidence if r not in known_e]
            errors += [f"memo[{i}]: unknown memo {r!r}" for r in m.resolves if r not in known_m]
            out.append(m.model_dump() | {"id": f"M{len(existing) + len(out) + 1}", "at": _now()})
        if errors:
            return [], errors
        _append(cf.dir / "memos.jsonl", out)
    return [m["id"] for m in out], []


def _run(script: Path, case_dir: Path) -> tuple[str | None, str]:
    """Run a script inside the case directory. Returns (what it printed, "") or (None, why the run does not count)."""
    try:
        # -s -P: no user site-packages and no script directory on the import path; a fixed hash seed keeps set order stable.
        p = subprocess.run([sys.executable, "-s", "-P", str(script.resolve())], cwd=case_dir, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=DERIVE_SECONDS, stdin=subprocess.DEVNULL,
                           env=os.environ | {"PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        return None, f"the script ran longer than {DERIVE_SECONDS}s — compute less in one script"
    if p.returncode != 0:
        return None, f"the script failed (exit {p.returncode}):\n{p.stderr.strip()[-2000:]}"
    return p.stdout, ""


def derive(case_dir: Path, script: Path, what: str) -> tuple[str | None, str]:
    """Run a calculation over the sources and keep it as a computed result. Returns (ID, numbered output) or (None, error).

    The script and what it printed are stored side by side, so anyone — the gate first — can run it again and
    see the same thing. Evidence is then quoted from the output, verbatim, like evidence from a document.
    """
    cf = CaseFile(case_dir)
    started = time.monotonic()
    output, error = _run(script, case_dir)
    if output is None:
        return None, error
    lines = output.splitlines()
    if not lines:
        return None, "the script printed nothing — print the result you want to cite"
    if len(lines) > DERIVE_LINES:
        return None, f"the script printed {len(lines)} lines; a result may have at most {DERIVE_LINES} — aggregate, filter or take the top rows"
    with _locked(cf.dir):
        did = f"D{len(read_jsonl(cf.dir / 'derived.jsonl')) + 1}"
        (cf.dir / "derived").mkdir(exist_ok=True)
        shutil.copyfile(script, cf.dir / "derived" / f"{did}.py")
        (cf.dir / "derived" / f"{did}.txt").write_text(output, encoding="utf-8")
        _append(cf.dir / "derived.jsonl", [{
            "id": did, "what": what, "script": script.name, "script_sha256": _sha256(script),
            "output_sha256": _sha256(cf.dir / "derived" / f"{did}.txt"), "lines": len(lines),
            "seconds": round(time.monotonic() - started, 2), "at": _now()}])
    return did, read(case_dir, did)


def _rederive(cf: CaseFile, did: str) -> str | None:
    """Run a stored calculation again; an error message unless it prints exactly what was recorded."""
    d, script = cf.derived[did], cf.dir / "derived" / f"{did}.py"
    if not script.is_file() or _sha256(script) != d["script_sha256"]:
        return "its stored script was changed or removed"
    output, error = _run(script, cf.case_dir)
    if output is None:
        return f"cannot be reproduced: {error}"
    if hashlib.sha256(output.encode("utf-8")).hexdigest() != d["output_sha256"]:
        return "prints something else when run again — make the script deterministic (sort what it prints, no clock, no randomness)"
    return None


# ---- reading the case file -------------------------------------------------

def read(case_dir: Path, segment_id: str) -> str:
    cf = CaseFile(case_dir)
    seg = cf.segment(segment_id)
    src = cf.sources[seg["source"]]
    head = f"# {segment_id} — {cf.rel(src['id'])} ({'rows' if src['kind'] == 'table' else 'lines'} {seg['start']}-{seg['end']} of {src['units']})"
    if src["kind"] == "derived":
        head += f"\n# computed: {cf.derived[segment_id]['what']}"
    if src["kind"] == "image":
        return f"# {segment_id} — {cf.rel(src['id'])} (image)\nOpen it with the Read tool: {cf.path(src['id']).resolve()}"
    if src["kind"] != "table":
        return "\n".join([head] + [f"{no:>5}| {text}" for no, text in cf.lines(seg["source"], seg["start"], seg["end"])])
    body = [f"row {n:>4} | " + " | ".join(f"{k}={v}" for k, v in row.items()) for n, row in enumerate(cf.rows(segment_id), start=seg["start"])]
    return "\n".join([head] + body)


def _line(cf: CaseFile, r: dict) -> str:
    who = f" {r['speaker']}:" if r.get("speaker") else ""
    when = f" @{r['when'] or r['time']}" if r.get("when") or r.get("time") else ""
    flag = " ⚑" if r.get("anomaly") else ""
    return f"{r['id']} [{r['kind']}, {r['reliability']}{flag}] {cf.location(r)}{when} —{who} “{r['quote']}” → {r['shows']}"


def recall(case_dir: Path, ids: list[str] | None = None, person: str | None = None, source: str | None = None,
           text: str | None = None, memos: bool = False, context: int = 0) -> str:
    """Look evidence up in the case file instead of re-reading sources. Sorted by time when known."""
    cf = CaseFile(case_dir)
    recs = cf.records()
    if ids:
        recs = [r for r in recs if r["id"] in ids]
    if person:
        recs = [r for r in recs if any(person in p for p in r["people"] + [r.get("speaker") or ""])]
    if source:
        recs = [r for r in recs if r.get("source") == source]
    if text:
        recs = [r for r in recs if text.lower() in json.dumps(r, ensure_ascii=False).lower()]
    recs.sort(key=lambda r: (r.get("when") is None, r.get("when") or "", int(r["id"][1:])))
    out = []
    for r in recs:
        out.append(_line(cf, r))
        if context and r.get("lines"):
            a, b = r["lines"]
            out += [f"    {no:>5}| {t}" for no, t in cf.lines(r["source"], a - context, b + context)]
    if memos:
        done = {m_id for m in cf.memos() for m_id in m["resolves"]}
        for m in cf.memos():
            if (person or text) and not any(q and q.lower() in json.dumps(m, ensure_ascii=False).lower() for q in (person, text)):
                continue
            state = " (해결됨)" if m["id"] in done else ""
            subject = f" {m['subject']}:" if m.get("subject") else ""
            out.append(f"{m['id']} [{m['kind']}{state}]{subject} {m['text']} [{', '.join(m['evidence'])}]")
    return "\n".join(out) if out else "(해당 없음)"


def status(case_dir: Path) -> str:
    """Where the investigation stands — the first thing a fresh session reads."""
    cf = CaseFile(case_dir)
    reviewed, recs, memos = cf.reviewed(), cf.records(), cf.memos()
    out = ["## 자료"]
    for s in cf.sources.values():
        if s["kind"] == "derived":
            continue
        segs = [g["id"] for g in cf.by_source[s["id"]]]
        left = [g for g in segs if g not in reviewed]
        unit = {"text": "줄", "table": "행", "image": "장"}[s["kind"]]
        cols = f" 열: {', '.join(s['columns'])}" if s["kind"] == "table" else ""
        out.append(f"- {s['id']} ({s['kind']}, {s['units']}{unit}, sources/{s['path']}){cols} — 구간 {len(segs) - len(left)}/{len(segs)} 검토"
                   + (f", 남은 구간: {', '.join(left) if len(left) <= 12 else f'{left[0]} … {left[-1]} ({len(left)}개)'}" if left else ""))
    done = {m_id for m in memos for m_id in m["resolves"]}
    open_items = [m for m in memos if m["kind"] in ("question", "todo") and m["id"] not in done]
    out += ["", "## 사건 파일", f"- 증거 {len(recs)}건 (이상 사실 {sum(r['anomaly'] for r in recs)}건), 메모 {len(memos)}건"]
    out += [f"- 열린 {m['kind']} {m['id']}: {m['text']}" for m in open_items]
    cited = {r.get("source") for r in recs}
    out += [f"- 계산 결과 {d['id']} ({d['lines']}줄{'' if d['id'] in cited else ', 증거로 쓰이지 않음'}): {d['what']}" for d in cf.derived.values()]
    out.append(f"- verdict.json: {'있음' if (case_dir / 'verdict.json').exists() else '없음'}")
    return "\n".join(out)


# ---- gate ------------------------------------------------------------------

def validate(case_dir: Path, case: dict, report: Report) -> None:
    """Gate for method 'casefile': sources unchanged, every record re-checked, reasoning chained to evidence."""
    try:
        cf = CaseFile(case_dir)
    except FileNotFoundError:
        report.errors.append("casefile/sources.json: missing — run `b221 ingest`")
        return
    for sid, s in cf.sources.items():
        if not cf.path(sid).is_file() or _sha256(cf.path(sid)) != s["sha256"]:
            report.errors.append(f"{cf.rel(sid)}: changed or removed since {'it was computed' if s['kind'] == 'derived' else 'ingest'}")
    # A computed result counts only if running its script again prints the same thing. Results nothing cites are not evidence.
    cited = sorted({r.get("source") for r in cf.records()} & set(cf.derived), key=lambda d: int(d[1:]))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for did, err in zip(cited, pool.map(lambda d: _rederive(cf, d), cited)):
            if err:
                report.errors.append(f"computed result {did}: {err}")

    evidence, anomalies = {}, set()
    for raw in cf.records():
        try:
            r = Record.model_validate(raw)
        except ValidationError as e:
            report.errors.append(f"evidence {raw.get('id')}: {e.errors()[0]['msg']}")
            continue
        if r.id in evidence:
            report.errors.append(f"evidence: duplicate ID {r.id!r}")
        evidence[r.id] = r.kind
        if r.anomaly:
            anomalies.add(r.id)
        if r.kind == "common_knowledge":
            report.knowledge.append(r.id)
            continue
        if r.kind == "visual":
            report.visual.append(r.id)
        else:
            report.quotes += 1
        if r.source not in cf.sources:
            err = f"unknown source {r.source!r}"
        else:
            start, end = (r.row, r.row) if r.row is not None else (r.lines or (0, 0))
            err = _ground(cf, raw, r.source, start, end)[1]
        if err:
            report.ungrounded.append(r.id)
            report.errors.append(f"evidence {r.id}: {err}")

    reviewed = cf.reviewed()
    for kind in ("text", "table", "image"):
        segs = [g["id"] for g in cf.segments.values() if cf.sources[g["source"]]["kind"] == kind]
        if kind == "image" and not segs:
            continue
        report.coverage[kind] = f"{sum(g in reviewed for g in segs)}/{len(segs)}"
        # Documents and images are looked at in full; tables are queried, so partial coverage is reported, not refused.
        if kind != "table" and (left := [g for g in segs if g not in reviewed]):
            report.errors.append(f"unreviewed {kind} segments: {', '.join(left)}")
    for m in cf.memos():
        report.check_refs(f"memo {m['id']}", m["evidence"], set(evidence))

    try:
        v = FileVerdict.model_validate_json((case_dir / "verdict.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        report.errors.append("verdict.json: missing")
        return
    except ValidationError as e:
        report.errors += [f"verdict.json: {'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()]
        return
    options = answer_space(v, case, report)
    check_answer(v, case, options, report)

    seen: dict[str, Step] = {}
    for s in v.steps:
        where = f"verdict.steps[{s.id}]"
        if s.id in seen:
            report.errors.append(f"{where}: duplicate ID")
        report.check_refs(where, s.evidence, set(evidence))
        for ref in s.steps:
            if ref not in seen:
                report.errors.append(f"{where}: builds on {ref!r}, which is not an earlier step")
        if s.kind == "fact" and not s.evidence:
            report.errors.append(f"{where}: a fact needs evidence")
        if s.kind == "inference" and not (s.evidence or s.steps):
            report.errors.append(f"{where}: an inference needs evidence or earlier steps")
        seen[s.id] = s
    chain, todo = set(), [v.steps[-1].id]
    while todo:
        sid = todo.pop()
        if sid not in chain and sid in seen:
            chain.add(sid)
            todo += seen[sid].steps
    for sid in seen:
        if sid not in chain:
            report.errors.append(f"verdict.steps[{sid}]: not part of the chain that leads to the conclusion (last step)")
    used = {e for sid in chain for e in seen[sid].evidence}
    report.assumptions = sum(seen[sid].kind == "assumption" for sid in chain)
    report.check_refs("verdict.key_evidence", v.key_evidence, set(evidence))
    for ref in v.key_evidence:
        if ref in evidence and ref not in used:
            report.errors.append(f"verdict.key_evidence: {ref} is not used by any step leading to the conclusion")
    if report.visual and all(evidence.get(ref) in ("visual", "common_knowledge") for ref in v.key_evidence):
        report.errors.append("verdict.key_evidence: rests only on evidence code cannot check (what was seen in an image, "
                             "common knowledge); name evidence quoted from a document, a table row or a computed result")
    check_hypotheses(v, options, set(evidence), anomalies, report, require_challenge=False)
