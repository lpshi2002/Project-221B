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
