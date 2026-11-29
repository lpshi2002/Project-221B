"""Score solved runs against the answer key (prototype-221B.md §7 metrics)."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .casefile import CaseFile, FileVerdict, table_rows, text_lines
from .dataset import Puzzle
from .schema import Verdict


@dataclass
class CaseScore:
    id: str
    answer: str  # predicted, or "-" if no valid verdict
    truth: str
    correct: bool
    confidence: float | None
    gate_ok: bool  # latest validation passed
    first_quotes: int  # quotes checked on first validation
    first_ungrounded: int
    first_dangling: int
    knowledge: int  # common_knowledge claims in the final state (not grounded in the text)
    attempts: int  # validation runs until the final state
    human_solve_rate: float | None  # None if the dataset has no per-puzzle figure
    answer_text: str | None = None  # open cases: the name the detective gave, before matching it to an option
    truth_listed: bool | None = None  # open cases: was the true answer among the detective's own candidates


def _log(case_dir: Path) -> list[dict]:
    path = case_dir / "validation_log.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def match_option(name: str, options: dict[str, str]) -> str | None:
    """The one option a free-text name refers to: all of its words are in the name, or the other way round.
    None if no option or several fit — those are matched by hand in mapping.json."""
    words = _words(name)
    exact = [k for k, v in options.items() if _words(v) == words]
    if len(exact) == 1:
        return exact[0]
    hits = [k for k, v in options.items() if words and (_words(v) <= words or words <= _words(v))]
    return hits[0] if len(hits) == 1 else None


def _mapped(name: str, options: dict[str, str], manual: dict[str, str]) -> str | None:
    """Option letter, 'none' (hand-checked: not among the options), or None (still unmatched)."""
    return manual.get(name) or match_option(name, options)


def score_case(case_dir: Path, puzzle: Puzzle, manual: dict[str, str] | None = None) -> CaseScore:
    log = _log(case_dir)
    first = log[0] if log else {"quotes": 0, "ungrounded": [], "dangling": []}
    last = log[-1] if log else {}
    try:
        raw = (case_dir / "verdict.json").read_text(encoding="utf-8")
        v = (FileVerdict if json.loads(raw).get("method") == "casefile" else Verdict).model_validate_json(raw)
        answer, confidence = v.answer, v.confidence
    except (FileNotFoundError, ValueError):
        v, answer, confidence = None, "-", None
    answer_text = truth_listed = None
    if v is not None and v.candidates:  # open case: translate the detective's own letter into an option letter
        answer_text = v.candidates.get(v.answer)
        mapped = {name: _mapped(name, puzzle.options, manual or {}) for name in v.candidates.values()}
        truth_listed = puzzle.answer in mapped.values()
        if answer != "insufficient":
            answer = mapped.get(answer_text) or "?"
    return CaseScore(
        id=puzzle.id,
        answer=answer,
        truth=puzzle.answer,
        correct=answer == puzzle.answer,
        confidence=confidence,
        gate_ok=bool(log) and log[-1]["ok"],
        first_quotes=first["quotes"],
        first_ungrounded=len(first["ungrounded"]),
        first_dangling=len(first["dangling"]),
        knowledge=len(last.get("knowledge", [])),
        attempts=len(log),
        human_solve_rate=puzzle.solve_rate,
        answer_text=answer_text,
        truth_listed=truth_listed,
    )


def score_run(run_dir: Path, puzzles: dict[str, Puzzle]) -> tuple[dict, list[CaseScore]]:
    meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    manual_path = run_dir / "mapping.json"  # hand-made matches for open answers: {case id: {name: option letter | "none"}}
    manual = json.loads(manual_path.read_text(encoding="utf-8")) if manual_path.exists() else {}
    cases = [score_case(run_dir / cid, puzzles[cid], manual.get(cid)) for cid in meta["ids"]]
    n = len(cases)
    quotes = sum(c.first_quotes for c in cases)
    scored = [c for c in cases if c.confidence is not None]
    human = [c.human_solve_rate for c in cases if c.human_solve_rate is not None]
    summary = {
        "run": run_dir.name,
        "method": meta["method"],
        "n": n,
        "accuracy": sum(c.correct for c in cases) / n,
        "abstained": sum(c.answer == "insufficient" for c in cases),
        "no_verdict": sum(c.answer == "-" for c in cases),
        "gate_pass": sum(c.gate_ok for c in cases),
        "first_pass_ungrounded_rate": (sum(c.first_ungrounded for c in cases) / quotes) if quotes else 0.0,
        "first_pass_dangling": sum(c.first_dangling for c in cases),
        "knowledge": sum(c.knowledge for c in cases),
        "brier": (sum((c.confidence - c.correct) ** 2 for c in scored) / len(scored)) if scored else None,
        "human_solve_rate": (sum(human) / len(human) / 100) if human else None,
        "open": bool(meta.get("open")),
        "truth_listed": sum(bool(c.truth_listed) for c in cases),
        "unmatched": [f"{c.id}: {c.answer_text!r}" for c in cases if c.answer == "?"],
    }
    return summary, cases


def vote(results: list[tuple[dict, list[CaseScore]]]) -> str:
    """Majority answer of several independent runs over the same cases; ties go to the higher total confidence.
    How many detectives agree is itself a confidence signal, so accuracy is also shown by agreement level."""
    ids = [c.id for c in results[0][1]]
    if any([c.id for c in cases] != ids for _, cases in results):
        raise ValueError("runs must cover the same cases in the same order")
    lines = [f"Vote of {len(results)} runs: {', '.join(s['run'] for s, _ in results)}", "",
             "| case | answers | voted | truth | ok | agree |", "|---|---|---|---|---|---|"]
    by_agreement: dict[int, list[bool]] = {}
    for row in zip(*(cases for _, cases in results)):
        tally: dict[str, list[float]] = {}
        for c in row:
            if c.answer not in ("-", "?"):
                tally.setdefault(c.answer, []).append(c.confidence or 0.0)
        voted = max(tally, key=lambda a: (len(tally[a]), sum(tally[a]))) if tally else "-"
        agree = len(tally.get(voted, []))
        ok = voted == row[0].truth
        by_agreement.setdefault(agree, []).append(ok)
        lines.append(f"| {row[0].id} | {' '.join(c.answer for c in row)} | {voted} | {row[0].truth} | {'✓' if ok else '✗'} | {agree}/{len(row)} |")
    total = [ok for oks in by_agreement.values() for ok in oks]
    lines += ["", f"**Voted accuracy: {sum(total)}/{len(total)} ({_pct(sum(total) / len(total))})**", "",
              "| detectives agreeing | cases | accuracy |", "|---|---|---|"]
    lines += [f"| {k}/{len(results)} | {len(v)} | {_pct(sum(v) / len(v))} |" for k, v in sorted(by_agreement.items(), reverse=True)]
    return "\n".join(lines) + "\n"


def key_recall(case_dir: Path, key: dict) -> dict:
    """Score a casefile case against a fixture key (fixtures/<name>/key.json).

    Each decisive item names a source file and a string found in it. An item is *recorded* when an evidence
    record points at that place (text: its lines cover the line, table: the same row), and *used* when such a
    record is cited by a reasoning step or listed as key evidence.
    """
    cf = CaseFile(case_dir)
    by_path = {s["path"]: s for s in cf.sources.values()}
    verdict_path = case_dir / "verdict.json"
    verdict = json.loads(verdict_path.read_text(encoding="utf-8")) if verdict_path.exists() else {}
    cited = set(verdict.get("key_evidence", [])) | {e for step in verdict.get("steps", []) for e in step.get("evidence", [])}
    records, items = cf.records(), []
    for item in key["decisive"]:
        src = by_path[item["source"]]
        if src["kind"] == "text":
            places = [no for no, text in text_lines(cf.path(src["id"])) if item["match"] in text]
            hits = [r for r in records if r["source"] == src["id"] and r.get("lines") and any(r["lines"][0] <= n <= r["lines"][1] for n in places)]
        else:
            places = [no for no, row in enumerate(table_rows(cf.path(src["id"]))[1], start=1) if item["match"] in ",".join(row.values())]
            hits = [r for r in records if r["source"] == src["id"] and r.get("row") in places]
        if len(places) != 1:
            raise ValueError(f"key item {item['match']!r} is found {len(places)} times in {item['source']}; it must be unique")
        ids = [r["id"] for r in hits]
        items.append({"source": item["source"], "match": item["match"], "recorded": ids, "used": [i for i in ids if i in cited]})
    text_segments = [g for g in cf.segments.values() if cf.sources[g["source"]]["kind"] == "text"]
    return {
        "case": case_dir.name, "answer": verdict.get("answer"), "correct": verdict.get("answer") == key["answer"],
        "recorded": sum(bool(i["recorded"]) for i in items), "used": sum(bool(i["used"]) for i in items), "decisive": len(items),
        "records": len(records), "cited_records": len(cited), "sources": len(cf.sources),
        "text_segments": len(text_segments), "items": items,
    }


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def render(results: list[tuple[dict, list[CaseScore]]]) -> str:
    lines = [
        "| run | method | n | accuracy | abstained | gate pass | 1st-pass ungrounded quotes | 1st-pass dangling IDs "
        "| common-knowledge claims | Brier | human solve rate |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s, _ in results:
        brier = "-" if s["brier"] is None else f"{s['brier']:.3f}"
        human = "-" if s["human_solve_rate"] is None else _pct(s["human_solve_rate"])
        lines.append(
            f"| {s['run']} | {s['method']} | {s['n']} | {_pct(s['accuracy'])} | {s['abstained']} "
            f"| {s['gate_pass']}/{s['n']} | {_pct(s['first_pass_ungrounded_rate'])} | {s['first_pass_dangling']} "
            f"| {s['knowledge']} | {brier} | {human} |"
        )
    for s, _ in results:
        if s["open"]:
            lines += ["", f"**{s['run']}** — options hidden. The true answer was among the detective's own candidates in "
                      f"{s['truth_listed']}/{s['n']} cases."]
            if s["unmatched"]:
                lines.append(f"Answers not yet matched to an option (counted wrong until mapping.json settles them): {'; '.join(s['unmatched'])}")
    for s, cases in results:
        lines += ["", f"### {s['run']} ({s['method']})", "",
                  "| case | answer | truth | ok | conf | gate | validations | human |", "|---|---|---|---|---|---|---|---|"]
        for c in cases:
            conf = "-" if c.confidence is None else f"{c.confidence:.2f}"
            human = "-" if c.human_solve_rate is None else f"{c.human_solve_rate:.0f}%"
            lines.append(
                f"| {c.id} | {c.answer} | {c.truth} | {'✓' if c.correct else '✗'} | {conf} "
                f"| {'pass' if c.gate_ok else 'FAIL'} | {c.attempts} | {human} |"
            )
    return "\n".join(lines) + "\n"
