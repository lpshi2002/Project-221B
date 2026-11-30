"""The casefile gate: records must match their source at the stated place, and the conclusion must chain back to them."""

import json

import pytest

from b221 import casefile, checks

STATEMENT = "Statement of Tom.\nI left at nine.\nI never went near the office\nthat night.\n"
CALLS = "start,caller,tower\n21:00,Ann,north\n22:31,Tom,harbor\n"
CASE = {"id": "c-1", "title": "Safe", "method": "casefile", "question": "Who took it?", "options": {"a": "Tom", "b": "Ann"}}


@pytest.fixture
def case(tmp_path):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "tom.txt").write_text(STATEMENT, encoding="utf-8")
    (tmp_path / "sources" / "calls.csv").write_text(CALLS, encoding="utf-8")
    (tmp_path / "case.json").write_text(json.dumps(CASE), encoding="utf-8")
    casefile.ingest(tmp_path)
    return tmp_path


def item(**kw):
    return {"kind": "claim", "speaker": "Tom", "people": ["Tom"], "reliability": "low", "shows": "alibi claim",
            "does_not_show": "where he was"} | kw


def record(case, segment, *items, note=""):
    path = case / "batch.json"
    path.write_text(json.dumps({"segment": segment, "evidence": list(items), "note": note}), encoding="utf-8")
    return casefile.record(case, path)


def solve(case, **verdict):
    """Record one text and one table item, then write a verdict that uses both."""
    assert record(case, "tom#1", item(quote="I never went near the office that night"))[0] == ["E1"]
    assert record(case, "calls#1", item(kind="record", speaker=None, row=2, fields={"caller": "Tom", "tower": "harbor"},
                                        reliability="high", anomaly=True))[0] == ["E2"]
    hyp = {"scenario": "s", "means": "m", "motive": "m", "opportunity": "o"}
    v = {
        "case_id": "c-1", "method": "casefile", "answer": "a", "confidence": 0.7, "key_evidence": ["E2"],
        "steps": [{"id": "S1", "kind": "fact", "claim": "Tom says he stayed away", "evidence": ["E1"]},
                  {"id": "S2", "kind": "fact", "claim": "Tom's phone was at the harbor", "evidence": ["E2"]},
                  {"id": "S3", "kind": "inference", "claim": "Tom lied about his alibi, so Tom", "steps": ["S1", "S2"]}],
        "hypotheses": [hyp | {"option": "a", "supporting": ["E2"], "status": "leading", "likelihood": 0.7},
                       hyp | {"option": "b", "status": "viable", "likelihood": 0.3}],
        "challenges": [{"target": "a", "attack": "someone else had his phone", "survived": True, "resolution": "no sign of that"}],
    } | verdict
    (case / "verdict.json").write_text(json.dumps(v), encoding="utf-8")
    return checks.validate(case, log=False)


def test_records_get_their_location_and_the_gate_passes(case):
    report = solve(case)
    assert report.ok, report.errors
    e1, e2 = casefile.CaseFile(case).records()
    assert e1["lines"] == [3, 4] and e1["source"] == "tom"  # the quote spans a line break
    assert e2["row"] == 2 and e2["quote"] == "caller=Tom; tower=harbor"
    assert report.coverage == {"text": "1/1", "table": "1/1"}


def test_invented_evidence_is_rejected_and_nothing_is_recorded(case):
    ids, errors = record(case, "tom#1", item(quote="I left at nine."), item(quote="I took the money"))
    assert ids == [] and "not found verbatim" in errors[0]
    ids, errors = record(case, "calls#1", item(kind="record", speaker=None, row=1, fields={"tower": "harbor"}))
    assert ids == [] and "does not match" in errors[0]
    assert casefile.CaseFile(case).records() == [] and casefile.CaseFile(case).reviewed() == set()


def test_gate_rechecks_records_and_sources(case):
    assert solve(case).ok
    path = case / "casefile" / "evidence.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace("tower=harbor", "tower=north").replace('"harbor"', '"north"'), encoding="utf-8")
    assert any("E2" in e and "does not match" in e for e in checks.validate(case, log=False).errors)
    (case / "sources" / "tom.txt").write_text(STATEMENT + "I confess.\n", encoding="utf-8")
    assert any("changed or removed since ingest" in e for e in checks.validate(case, log=False).errors)


def test_every_document_must_be_reviewed(case):
    record(case, "calls#1", note="nothing relevant")
    (case / "verdict.json").write_text("{}", encoding="utf-8")
    assert any("unreviewed text segments: tom#1" in e for e in checks.validate(case, log=False).errors)


def test_conclusion_must_chain_back_to_evidence(case):
    loose = [{"id": "S1", "kind": "fact", "claim": "Tom says he stayed away", "evidence": ["E1"]},
             {"id": "S2", "kind": "fact", "claim": "unsupported"},
             {"id": "S3", "kind": "inference", "claim": "so Tom", "steps": ["S1", "S9"]}]
    errors = solve(case, steps=loose).errors
    assert any("S2" in e and "a fact needs evidence" in e for e in errors)
    assert any("S3" in e and "not an earlier step" in e for e in errors)
    assert any("S2" in e and "not part of the chain" in e for e in errors)
    assert any("E2 is not used by any step" in e for e in errors)


def test_table_segments_read_from_their_offset_match_the_whole_table(tmp_path, monkeypatch):
    """Segments are read by seeking into the file; quoted line breaks, blank lines and ragged rows must not shift the rows."""
    monkeypatch.setattr(casefile, "SEG_ROWS", 2)
    table = 'when,who,note\n1,김,"두 줄\n짜리 칸"\n\n2,박,"쉼표, 있음"\n3,이\n4,최,a,extra\n5,정,끝\n'
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "log.csv").write_text(table, encoding="utf-8")
    manifest = casefile.ingest(tmp_path)
    whole = casefile.table_rows(tmp_path / "sources" / "log.csv")[1]
    assert [s["end"] for s in manifest["segments"]] == [2, 4, 5] and len(whole) == 5

    def by_segment():
        cf = casefile.CaseFile(tmp_path)
        return [row for seg in cf.segments for row in cf.rows(seg)], [cf.row("log", n) for n in range(0, 7)]

    rows, picked = by_segment()
    assert rows == whole and picked == [None, *whole, None]
    assert whole[0]["note"] == "두 줄\n짜리 칸" and whole[2]["note"] is None and whole[3][None] == ["extra"]
    # A manifest written before segments carried offsets is read by counting rows from the top.
    path = tmp_path / "casefile" / "sources.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    old["segments"] = [{k: v for k, v in s.items() if k != "offset"} for s in old["segments"]]
    path.write_text(json.dumps(old), encoding="utf-8")
    assert by_segment() == (rows, picked)


def test_sessions_recording_at_once_get_distinct_ids(case):
    from concurrent.futures import ThreadPoolExecutor

    def one(i):
        path = case / f"batch{i}.json"
        path.write_text(json.dumps({"segment": "tom#1", "evidence": [item(quote="I left at nine.")] * 3}), encoding="utf-8")
        return casefile.record(case, path)[0]

    with ThreadPoolExecutor(8) as pool:
        ids = [i for batch in pool.map(one, range(40)) for i in batch]
    stored = [r["id"] for r in casefile.CaseFile(case).records()]
    assert len(ids) == 120 and sorted(ids, key=lambda i: int(i[1:])) == stored == [f"E{n}" for n in range(1, 121)]


COUNT = "import csv\nrows = list(csv.DictReader(open('sources/calls.csv', encoding='utf-8')))\nprint('calls by Tom:', sum(r['caller'] == 'Tom' for r in rows))\n"


def derive(case, code, name="count.py"):
    (case / name).write_text(code, encoding="utf-8")
    return casefile.derive(case, case / name, "how often Tom called")


def test_a_computed_result_is_quoted_like_a_document_and_rerun_by_the_gate(case):
    did, shown = derive(case, COUNT)
    assert did == "D1" and "1| calls by Tom: 1" in shown
    derived = item(kind="derived", speaker=None, reliability="high", quote="calls by Tom: 1")
    assert record(case, "D1", derived | {"quote": "calls by Tom: 7"})[1]  # not what the script printed
    assert "only for that" in record(case, "D1", derived | {"kind": "observation"})[1][0]
    assert "only for that" in record(case, "tom#1", item(kind="derived", quote="I left at nine."))[1][0]
    assert record(case, "D1", derived)[0] == ["E1"]
    assert solve_with(case, extra=["E1"]).ok
    assert casefile.CaseFile(case).location(casefile.CaseFile(case).records()[0]) == "casefile/derived/D1.txt:1"


def solve_with(case, extra):
    """The verdict of solve(), also resting on the evidence IDs in `extra` (which come first, so E2 and E3 are the usual pair)."""
    assert record(case, "tom#1", item(quote="I never went near the office that night"))[0] == ["E2"]
    assert record(case, "calls#1", item(kind="record", speaker=None, row=2, fields={"caller": "Tom"}, reliability="high", anomaly=True))[0] == ["E3"]
    hyp = {"scenario": "s", "means": "m", "motive": "m", "opportunity": "o"}
    v = {"case_id": "c-1", "method": "casefile", "answer": "a", "confidence": 0.7, "key_evidence": ["E3"],
         "steps": [{"id": "S1", "kind": "fact", "claim": "Tom was at the harbor and called once", "evidence": ["E2", "E3", *extra]}],
         "hypotheses": [hyp | {"option": "a", "supporting": ["E3"], "status": "leading", "likelihood": 0.7},
                        hyp | {"option": "b", "status": "viable", "likelihood": 0.3}]}
    (case / "verdict.json").write_text(json.dumps(v), encoding="utf-8")
    return checks.validate(case, log=False)


def test_the_gate_refuses_a_result_it_cannot_reproduce(case):
    assert derive(case, "import os\nprint(os.urandom(8).hex())\n")[0] == "D1"
    quote = (case / "casefile" / "derived" / "D1.txt").read_text(encoding="utf-8").strip()
    assert record(case, "D1", item(kind="derived", speaker=None, quote=quote))[0] == ["E1"]
    assert any("D1" in e and "prints something else" in e for e in solve_with(case, extra=["E1"]).errors)
    # An uncited result is not evidence, so it is not re-run; an edited output is caught like an edited source.
    assert derive(case, COUNT)[0] == "D2"
    (case / "casefile" / "derived" / "D2.txt").write_text("calls by Tom: 9\n", encoding="utf-8")
    assert any("D2.txt: changed or removed" in e for e in checks.validate(case, log=False).errors)


def test_a_run_that_fails_or_dumps_the_table_is_not_kept(case):
    assert "exit 1" in derive(case, "raise SystemExit(1)\n")[1]
    assert "printed nothing" in derive(case, "pass\n")[1]
    assert "at most" in derive(case, f"print('x\\n' * {casefile.DERIVE_LINES + 1})\n")[1]
    assert casefile.CaseFile(case).derived == {}


def test_an_image_is_reviewed_and_what_was_seen_is_marked_as_unchecked(case):
    (case / "sources" / "map.png").write_bytes(b"\x89PNG not really an image")
    casefile.ingest(case)
    assert "Read tool" in casefile.read(case, "map#1")
    seen = item(kind="visual", speaker=None, quote="the office is next to the harbor gate")
    assert "only for that" in record(case, "map#1", seen | {"kind": "observation"})[1][0]
    assert "only for that" in record(case, "tom#1", item(kind="visual", quote="I left at nine."))[1][0]
    assert "what the image shows" in record(case, "map#1", seen | {"quote": " "})[1][0]
    assert record(case, "map#1", seen)[0] == ["E1"]
    report = solve_with(case, extra=["E1"])
    assert report.ok and report.visual == ["E1"] and report.quotes == 2 and report.coverage["image"] == "1/1"
    assert casefile.CaseFile(case).location(casefile.CaseFile(case).records()[0]) == "sources/map.png"
    # The conclusion may use what was seen, but may not rest on it alone.
    v = json.loads((case / "verdict.json").read_text(encoding="utf-8")) | {"key_evidence": ["E1"]}
    (case / "verdict.json").write_text(json.dumps(v), encoding="utf-8")
    assert any("rests only on evidence code cannot check" in e for e in checks.validate(case, log=False).errors)


def test_an_image_nobody_looked_at_fails_the_gate(case):
    (case / "sources" / "map.png").write_bytes(b"x")
    casefile.ingest(case)
    (case / "verdict.json").write_text("{}", encoding="utf-8")
    assert any("unreviewed image segments: map#1" in e for e in checks.validate(case, log=False).errors)
