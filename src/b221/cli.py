"""b221 — deterministic tools for the 221B harness.

The reasoning itself is done by the agent (Claude Code / Codex) following
.agents/skills/221b-investigate; this CLI prepares case files, launches one
fresh detective session per case (`solve`), gates the agent's output, and
scores runs.
"""

import argparse
import hashlib
import json
import random
import re
import shutil
import string
import sys
from datetime import datetime
from pathlib import Path

from . import ROOT, RUNS, SKILL, casefile, checks, dataset, report, runner, score
from .schema import CaseModel, Verdict

# "full" (structured plus a self-refutation step) was dropped on 2026-11-26: across three experiments its
# challenges never changed an answer. Old full runs still validate and score; new ones cannot be prepared.
METHODS = ["baseline", "structured", "casefile"]
SCHEMAS = {"case_model": CaseModel, "verdict": Verdict, "record": casefile.Batch, "memo": casefile.MemoIn,
           "file_verdict": casefile.FileVerdict}


def _case_md(case: dict) -> str:
    opts = ("\n".join(f"- ({k}) {v}" for k, v in case["options"].items()) if "options" in case else
            "None are given. Work out the candidates yourself and list them in `candidates`.")
    return (
        f"# {case['id']} — {case['title']}\n\n"
        f"Method: **{case['method']}**\n\n"
        f"## Question\n\n{case['question']}\n\n## Options\n\n{opts}\n\n"
        + (f"## Case text\n\n{case['text']}\n" if "text" in case else
           "## Sources\n\nThe originals are under `sources/`. Start with `uv run b221 status <case dir>`.\n")
    )


def _write_case(case_dir: Path, case: dict, sources: Path | None = None) -> None:
    """Write a case directory. A casefile case keeps its material under sources/ instead of in case.json."""
    case_dir.mkdir(parents=True, exist_ok=False)
    if case["method"] == "casefile":
        if sources:
            shutil.copytree(sources, case_dir / "sources")
        else:
            (case_dir / "sources").mkdir()
            # One sentence per line, so that an evidence location (file + lines) points at something specific.
            story = re.sub(r"(?<=[.!?”\"])[ \t]+", "\n", case.pop("text"))
            (case_dir / "sources" / "story.txt").write_text(story + "\n", encoding="utf-8")
        casefile.ingest(case_dir)
    (case_dir / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    (case_dir / "case.md").write_text(_case_md(case), encoding="utf-8")


def cmd_fetch(args) -> int:
    dataset.fetch(args.dataset)
    print(f"saved {dataset.PATHS[args.dataset]} ({len(dataset.load(args.dataset))} puzzles)")
    return 0


def cmd_prepare(args) -> int:
    puzzles = dataset.load(args.dataset)
    if args.hardest and any(p.solve_rate is None for p in puzzles):
        print(f"--hardest needs human solve rates, which the {args.dataset} dataset does not have", file=sys.stderr)
        return 2
    if args.ids:
        index = {p.id: p for p in puzzles}
        chosen = [index[i] for i in args.ids.split(",")]
    elif args.hardest:
        ranked = sorted(puzzles, key=lambda p: (p.solve_rate, p.id))
        chosen = sorted(ranked[args.skip : args.skip + args.n], key=lambda p: p.id)
    else:
        chosen = sorted(random.Random(args.seed).sample(puzzles, args.n), key=lambda p: p.id)
    run = args.run or f"{datetime.now():%Y%m%d-%H%M}-{args.method}"
    run_dir = RUNS / run
    run_dir.mkdir(parents=True, exist_ok=False)
    for p in chosen:
        # The answer and the author's solution never enter the case directory; with --open, neither do the options.
        case = {"id": p.id, "title": p.title, "method": args.method, "text": p.text, "question": p.question}
        if args.open:
            ask = "The story ends with a mystery." if p.question == dataset.TD_QUESTION else p.question
            case["question"] = ask + " No answer options are given: name the person (or thing) the story is asking about."
        else:
            case["options"] = p.options
        _write_case(run_dir / p.id, case)
    selection = "ids" if args.ids else f"hardest[{args.skip}:{args.skip + args.n}]" if args.hardest else f"seed={args.seed}"
    meta = {
        "method": args.method, "dataset": args.dataset, "open": args.open, "ids": [p.id for p in chosen], "selection": selection,
        # which version of the reasoning procedure the detectives will read
        "skill_sha": hashlib.sha256(SKILL.read_bytes()).hexdigest()[:12],
        "created": datetime.now().isoformat(),
    }
    (run_dir / "run.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(run_dir.relative_to(ROOT))
    for p in chosen:
        print(f"  {(run_dir / p.id).relative_to(ROOT)}")
    return 0


def cmd_new(args) -> int:
    suspects = [s.strip() for s in (args.suspects or "").split(";") if s.strip()]
    if bool(suspects) == args.open or (suspects and not 2 <= len(suspects) <= 26):
        print("give --suspects 'A; B; …' (2-26 names), or --open to let the detective name its own candidates", file=sys.stderr)
        return 2
    if bool(args.text) == bool(args.sources):
        print("give exactly one of --text (one story file) or --sources (a directory of documents and tables)", file=sys.stderr)
        return 2
    case_dir = RUNS / "adhoc" / args.name
    case = {"id": args.name, "title": args.title or args.name, "method": "casefile" if args.sources else args.method,
            "question": args.question}
    if suspects:
        case["options"] = dict(zip(string.ascii_lowercase, suspects))
    if args.text:
        case["text"] = Path(args.text).read_text(encoding="utf-8").strip()
    _write_case(case_dir, case, Path(args.sources) if args.sources else None)
    print(case_dir.relative_to(ROOT))
    return 0


def _result(ids: list[str], errors: list[str]) -> int:
    if errors:
        print(f"REJECTED — nothing was recorded, {len(errors)} issue(s):")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"recorded {', '.join(ids) if ids else '(segment marked reviewed, no evidence)'}")
    return 0


def cmd_ingest(args) -> int:
    m = casefile.ingest(Path(args.case_dir))
    print(f"{len(m['sources'])} sources, {len(m['segments'])} segments")
    return 0


def cmd_status(args) -> int:
    print(casefile.status(Path(args.case_dir)))
    return 0


def cmd_read(args) -> int:
    print(casefile.read(Path(args.case_dir), args.segment))
    return 0


def _in_case(case_dir: str, name: str) -> Path | None:
    """A file the detective names either from the repo root or from inside its case directory."""
    for path in (Path(name), Path(case_dir) / name):
        if path.is_file():
            return path
    print(f"no such file: {name} (looked in the current directory and in {case_dir})", file=sys.stderr)
    return None


def cmd_record(args) -> int:
    path = _in_case(args.case_dir, args.batch)
    return _result(*casefile.record(Path(args.case_dir), path)) if path else 2


def cmd_memo(args) -> int:
    path = _in_case(args.case_dir, args.memo)
    return _result(*casefile.memo(Path(args.case_dir), path)) if path else 2


def cmd_derive(args) -> int:
    path = _in_case(args.case_dir, args.script)
    if not path:
        return 2
    did, text = casefile.derive(Path(args.case_dir), path, args.what)
    print(f"computed {did} — cite it by recording evidence of kind 'derived' with segment {did!r}\n{text}" if did
          else f"REJECTED — nothing was kept: {text}")
    return 0 if did else 1


def cmd_recall(args) -> int:
    print(casefile.recall(Path(args.case_dir), ids=args.id.split(",") if args.id else None, person=args.person,
                          source=args.source, text=args.text, memos=args.memos, context=args.context))
    return 0


def cmd_solve(args) -> int:
    results = runner.solve(Path(args.run_dir), jobs=args.jobs, model=args.model, effort=args.effort,
                           timeout=args.timeout, only=args.ids.split(",") if args.ids else None)
    print(runner.render(results))
    leaked = [r.id for r in results if any(a.leaks for a in r.attempts)]
    if leaked:
        print(f"BLINDING VIOLATION in {', '.join(leaked)} — see {args.run_dir}/{runner.LOGS}/solve.json; exclude these cases")
    return 1 if leaked or not all(r.gate_ok for r in results) else 0


def cmd_validate(args) -> int:
    report = checks.validate(Path(args.case_dir), log=not args.no_log)
    if report.ok:
        print(f"PASS — {report.quotes} quotes grounded, all IDs resolve")
        return 0
    print(f"FAIL — {len(report.errors)} issue(s):")
    for e in report.errors:
        print(f"  - {e}")
    return 1


def cmd_report(args) -> int:
    print(report.write(Path(args.case_dir)))
    return 0


def cmd_score(args) -> int:
    puzzles = dataset.by_id()
    results = [score.score_run(Path(r), puzzles) for r in args.runs]
    out = score.render(results)
    print(out)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out, encoding="utf-8")
    return 0


def cmd_key(args) -> int:
    key = json.loads(Path(args.key).read_text(encoding="utf-8"))
    for case_dir in args.case_dirs:
        r = score.key_recall(Path(case_dir), key)
        print(f"{r['case']}: answer {r['answer']} ({'correct' if r['correct'] else 'wrong'}), decisive evidence recorded "
              f"{r['recorded']}/{r['decisive']}, used in the conclusion {r['used']}/{r['decisive']} "
              f"({r['records']} records, {r['cited_records']} cited, {r['sources']} sources)")
        for i in r["items"]:
            print(f"  {'used' if i['used'] else 'recorded' if i['recorded'] else 'MISSED':8} {i['source']}: {i['match']}  {','.join(i['recorded'])}")
    return 0


def cmd_vote(args) -> int:
    puzzles = dataset.by_id()
    out = score.vote([score.score_run(Path(r), puzzles) for r in args.runs])
    print(out)
    if args.out:
        Path(args.out).write_text(out, encoding="utf-8")
    return 0


def cmd_schema(args) -> int:
    print(json.dumps(SCHEMAS[args.which].model_json_schema(), indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="b221", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fetch", help="download a dataset into data/")
    p.add_argument("--dataset", choices=list(dataset.PATHS), default="td", help="td: True Detective, musr: MuSR murder mysteries")
    p.set_defaults(fn=cmd_fetch)

    p = sub.add_parser("prepare", help="create a run with blinded case directories")
    p.add_argument("--method", choices=METHODS, required=True)
    p.add_argument("--dataset", choices=list(dataset.PATHS), default="td")
    p.add_argument("--open", action="store_true", help="hide the answer options: the detective names its own candidates "
                   "and the answer is matched to the options only when scoring")
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--ids", help="comma-separated puzzle IDs (overrides --n/--seed)")
    p.add_argument("--hardest", action="store_true", help="take the N puzzles with the lowest human solve rate")
    p.add_argument("--skip", type=int, default=0, help="with --hardest: skip the K hardest (for a held-out set)")
    p.add_argument("--run", help="run name (default: timestamp-method)")
    p.set_defaults(fn=cmd_prepare)

    p = sub.add_parser("new", help="create an ad-hoc case from your own text")
    p.add_argument("name")
    p.add_argument("--text", help="file with the case text")
    p.add_argument("--sources", help="directory of documents (.txt .md) and tables (.csv); makes a casefile case")
    p.add_argument("--suspects", help="'A; B; C' — become options a, b, c")
    p.add_argument("--open", action="store_true", help="give no options: the detective lists its own candidates")
    p.add_argument("--title")
    p.add_argument("--question", default="Who is responsible?")
    p.add_argument("--method", choices=METHODS, default="structured")
    p.set_defaults(fn=cmd_new)

    p = sub.add_parser("solve", help="solve every case of a run with one fresh `claude -p` detective each")
    p.add_argument("run_dir")
    p.add_argument("--jobs", type=int, default=3, help="cases solved in parallel")
    p.add_argument("--model", help="passed to claude --model (default: the CLI's default model)")
    p.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], help="passed to claude --effort")
    p.add_argument("--timeout", type=int, default=1800, help="seconds per attempt")
    p.add_argument("--ids", help="comma-separated case IDs to (re)solve instead of the whole run")
    p.set_defaults(fn=cmd_solve)

    for name, fn, extra, text in [
        ("ingest", cmd_ingest, None, "casefile: index sources/ into segments"),
        ("status", cmd_status, None, "casefile: what has been reviewed and what is open"),
        ("read", cmd_read, "segment", "casefile: print one segment with line or row numbers"),
        ("record", cmd_record, "batch", "casefile: add one segment's evidence from a JSON file (checked against the source)"),
        ("memo", cmd_memo, "memo", "casefile: add working memos from a JSON file"),
    ]:
        p = sub.add_parser(name, help=text)
        p.add_argument("case_dir")
        if extra:
            p.add_argument(extra)
        p.set_defaults(fn=fn)

    p = sub.add_parser("derive", help="casefile: run a calculation over the sources and keep its output as a computed result")
    p.add_argument("case_dir")
    p.add_argument("script", help="a Python script that reads sources/ (paths relative to the case directory) and prints the result")
    p.add_argument("--what", required=True, help="one line: what this computes and why")
    p.set_defaults(fn=cmd_derive)

    p = sub.add_parser("recall", help="casefile: look up recorded evidence, sorted by time")
    p.add_argument("case_dir")
    p.add_argument("--id", help="comma-separated evidence IDs")
    p.add_argument("--person")
    p.add_argument("--source")
    p.add_argument("--text", help="substring to search in the records")
    p.add_argument("--memos", action="store_true", help="also list memos")
    p.add_argument("--context", type=int, default=0, help="show N source lines around each text record")
    p.set_defaults(fn=cmd_recall)

    p = sub.add_parser("validate", help="gate a case directory (schema, IDs, quote grounding)")
    p.add_argument("case_dir")
    p.add_argument("--no-log", action="store_true", help="do not record this attempt")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("report", help="render report.md from verdict.json / case_model.json")
    p.add_argument("case_dir")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("key", help="casefile: score cases against a fixture key (decisive evidence recorded and used)")
    p.add_argument("key", help="fixtures/<name>/key.json")
    p.add_argument("case_dirs", nargs="+")
    p.set_defaults(fn=cmd_key)

    p = sub.add_parser("score", help="score one or more runs against the answer key")
    p.add_argument("runs", nargs="+")
    p.add_argument("--out", help="also write the markdown table here")
    p.set_defaults(fn=cmd_score)

    p = sub.add_parser("vote", help="majority answer of several independent runs over the same cases")
    p.add_argument("runs", nargs="+")
    p.add_argument("--out", help="also write the markdown table here")
    p.set_defaults(fn=cmd_vote)

    p = sub.add_parser("schema", help="print a JSON schema")
    p.add_argument("which", choices=list(SCHEMAS))
    p.set_defaults(fn=cmd_schema)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except (ValueError, FileNotFoundError) as e:  # bad input (unknown segment, missing dataset or case file), not a bug
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
