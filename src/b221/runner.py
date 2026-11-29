"""Run a prepared benchmark by launching one fresh `claude -p` detective per case.

This is the automated form of the 221b-eval skill's step 2–3 (assign, check,
retry once). Each case gets its own non-interactive Claude Code session running
the `221b-detective` agent (.claude/agents/221b-detective.md), so no context is
shared between cases or methods.

Blinding is enforced three ways: permission rules deny reads of data/, results/
and every other run or case directory; writes are only allowed inside the case
directory; and the session transcript is audited afterwards for any tool call
that mentions a forbidden path.
"""

import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from . import ROOT, RUNS, SKILL, checks, report
from .schema import CaseModel, Verdict

LOGS = "_logs"  # per-run directory for transcripts; never readable by detectives
AGENT = "221b-detective"
# Bash commands the detective needs: the gate, the report, schemas, and calculations (SKILL.md).
BASH_ALLOW = ["uv run b221 validate *", "uv run b221 report *", "uv run b221 schema *", "uv run python -c *",
              # casefile method: the detective works its case file through these
              "uv run b221 status *", "uv run b221 read *", "uv run b221 record *", "uv run b221 memo *", "uv run b221 recall *",
              "uv run b221 derive *"]
# Host variables that would make the child act as part of this session (bare mode, messaging socket, …).
_HOST_ENV = re.compile(r"^(CLAUDE|AI_AGENT$|BAGGAGE$|CODEX_COMPANION)")
_RUN_PATH = re.compile(r"runs/([\w.-]+)(?:/([\w.-]+))?")
INLINE = ("baseline", "structured", "full")  # methods whose whole input fits in the first message ("full" only in old runs)


def assignment(case_rel: str, retry: bool) -> str:
    msg = f"사건 폴더: {case_rel}\n221b-investigate 절차로 풀고 게이트를 통과시켜라. 사건 폴더 밖은 읽지 마라."
    if retry:
        msg += "\n이전 탐정이 끝내지 못했다. 폴더에 남은 파일을 이어서 고쳐 게이트를 통과시켜라."
    return msg


def briefing() -> str:
    """The skill document and the output formats, appended to the system prompt.

    A session costs most where it reads fresh text. This text is the same for every case, so it sits in the
    system prompt, where the API caches it across sessions: only the first session of a run pays full price for it.
    The detective gets the same words it used to fetch itself with Read and `b221 schema`.
    """
    schemas = "\n\n".join(f"### `uv run b221 schema {name}`\n\n```json\n{json.dumps(m.model_json_schema(), ensure_ascii=False)}\n```"
                          for name, m in (("verdict", Verdict), ("case_model", CaseModel)))
    return (
        "# 이 실행의 방식\n\n"
        "아래에 `.agents/skills/221b-investigate/SKILL.md`의 전문과 출력 형식이 들어 있다. 파일을 다시 읽거나 "
        "`b221 schema`를 실행하지 않는다. 사건의 `case.md`는 배정 메시지에 전문이 들어 있다.\n"
        "⑤ 게이트와 ⑥ 보고서는 실행기가 대신 수행한다. `verdict.json`(방식에 따라 `case_model.json`도)을 사건 폴더에 "
        "쓰면 네 일은 끝난다. `b221 validate`와 `b221 report`는 실행하지 않는다. 게이트가 실패하면 오류 목록과 함께 "
        "다시 배정된다.\n마지막에 한 줄로 반환한다: `<case-id> answer=<x|insufficient> confidence=<0.xx>`\n\n"
        f"# SKILL.md 전문\n\n{SKILL.read_text(encoding='utf-8')}\n\n# 출력 형식\n\n{schemas}\n"
    )


def inline_assignment(case_dir: Path, errors: list[str]) -> str:
    msg = (f"사건 폴더: {case_dir.relative_to(ROOT)}\n221b-investigate 절차로 풀어라. 사건 폴더 밖은 읽지 마라.\n\n"
           f"--- case.md ---\n{(case_dir / 'case.md').read_text(encoding='utf-8')}")
    if errors:
        msg += ("\n--- 게이트 실패 ---\n이전 탐정의 결과가 게이트를 통과하지 못했다. 폴더에 남은 파일을 읽고 아래 오류를 고쳐라.\n"
                + "\n".join(f"- {e}" for e in errors))
    return msg


def settings(case_dir: Path) -> dict:
    """Permission rules confining one detective to its own case directory."""
    case_dir = case_dir.resolve()
    run_dir = case_dir.parent
    blocked = [ROOT / "data", ROOT / "results", ROOT / "fixtures", run_dir / LOGS]
    blocked += [d for d in RUNS.iterdir() if d.is_dir() and d != run_dir]
    blocked += [d for d in run_dir.iterdir() if d.is_dir() and d not in (case_dir, run_dir / LOGS)]
    deny = [f"Read(/{d}/**)" for d in blocked] + ["WebFetch", "WebSearch"]
    allow = ["Read", "Glob", "Grep", f"Write(/{case_dir}/**)", f"Edit(/{case_dir}/**)"]
    allow += [f"Bash({c})" for c in BASH_ALLOW]
    # Calculations kept as script files: multi-line `python -c` commands are often refused by the permission matcher.
    allow.append(f"Bash(uv run python {case_dir.relative_to(ROOT)}/work/*)")
    return {"permissions": {"allow": allow, "deny": deny}, "autoMemoryEnabled": False}


def audit(events: list[dict], run: str, case: str) -> list[str]:
    """Tool calls in a transcript that touch paths outside the detective's case."""
    leaks = []
    for ev in events:
        if ev.get("type") != "assistant":
            continue
        for block in ev.get("message", {}).get("content", []):
            if block.get("type") != "tool_use":
                continue
            text = json.dumps(block.get("input", {}), ensure_ascii=False)
            bad = [m for m in ("data/", "results/", "fixtures/", "true-detective", f"{LOGS}/") if m in text]
            for r, c in _RUN_PATH.findall(text):
                if r != run or (c and c != case):
                    bad.append(f"runs/{r}/{c}".rstrip("/"))
            if block.get("name") in ("WebFetch", "WebSearch"):
                bad.append(block["name"])
            if bad:
                leaks.append(f"{block.get('name')}: {', '.join(sorted(set(bad)))}")
    return leaks


@dataclass
class Attempt:
    returncode: int
    seconds: float
    result: str = ""
    is_error: bool = False
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    turns: int = 0
    model: str = ""
    leaks: list[str] = field(default_factory=list)


@dataclass
class CaseRun:
    id: str
    attempts: list[Attempt] = field(default_factory=list)
    gate_ok: bool = False


def _attempt(case_dir: Path, n: int, model: str | None, effort: str | None, timeout: int,
             errors: list[str] | None = None) -> Attempt:
    """One detective session. `errors` (a list, possibly empty) selects the inline form of the assignment."""
    run, case = case_dir.parent.name, case_dir.name
    log = case_dir.parent / LOGS / f"{case}.{n}.jsonl"
    prompt = assignment(str(case_dir.relative_to(ROOT)), retry=n > 1) if errors is None else inline_assignment(case_dir, errors)
    cmd = [
        "claude", "-p", prompt,
        "--agent", AGENT, "--output-format", "stream-json", "--verbose",
        "--permission-mode", "dontAsk", "--settings", json.dumps(settings(case_dir)),
        "--strict-mcp-config", "--no-session-persistence",
    ]
    if errors is not None:
        cmd += ["--append-system-prompt", briefing(), "--exclude-dynamic-system-prompt-sections"]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    env = {k: v for k, v in os.environ.items() if not _HOST_ENV.match(k)}
    start = time.monotonic()
    with log.open("w", encoding="utf-8") as out:
        try:
            rc = subprocess.run(cmd, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            rc = -1
    events = []
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass  # stderr noise is kept in the log file for debugging
    a = Attempt(returncode=rc, seconds=round(time.monotonic() - start, 1), leaks=audit(events, run, case))
    for ev in events:
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            a.model = ev.get("model", "")
        if ev.get("type") == "result":
            usage = ev.get("usage", {})
            a.result, a.is_error = str(ev.get("result", ""))[-300:], bool(ev.get("is_error"))
            a.cost_usd, a.turns = ev.get("total_cost_usd", 0.0), ev.get("num_turns", 0)
            a.input_tokens = sum(usage.get(k, 0) for k in
                                 ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            a.output_tokens = usage.get("output_tokens", 0)
    if rc == -1:
        a.result = f"timeout after {timeout}s"
    return a


def solve_case(case_dir: Path, model: str | None, effort: str | None, timeout: int) -> CaseRun:
    """Solve one case. A crash is recorded as a failed attempt: one bad case must not lose the record of a whole run."""
    cr = CaseRun(id=case_dir.name)
    try:
        _solve_case(cr, case_dir, model, effort, timeout)
    except Exception as e:
        cr.gate_ok = False
        cr.attempts.append(Attempt(returncode=-2, seconds=0.0, result=f"runner error: {e!r}", is_error=True))
    return cr


def _solve_case(cr: CaseRun, case_dir: Path, model: str | None, effort: str | None, timeout: int) -> None:
    method = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))["method"]
    if method not in INLINE:  # casefile: the detective works its case file over many steps and gates itself
        for n in (1, 2):  # one retry, as in the 221b-eval skill
            cr.attempts.append(_attempt(case_dir, n, model, effort, timeout))
            cr.gate_ok = (case_dir / "verdict.json").exists() and checks.validate(case_dir, log=False).ok
            if cr.gate_ok:
                break
        return
    errors: list[str] = []
    log = case_dir / "validation_log.jsonl"
    for n in (1, 2, 3):  # the gate allows three tries; each fix is a fresh session given the gate's errors
        before = log.stat().st_size if log.exists() else 0
        cr.attempts.append(_attempt(case_dir, n, model, effort, timeout, errors))
        # The gate runs here, not in the session. Its log is the hallucination record, so write it exactly once per try.
        self_gated = log.exists() and log.stat().st_size > before
        result = checks.validate(case_dir, log=not self_gated)
        cr.gate_ok, errors = result.ok, result.errors
        if cr.gate_ok:
            report.write(case_dir)
            break


def solve(run_dir: Path, jobs: int = 3, model: str | None = None, effort: str | None = None,
          timeout: int = 1800, only: list[str] | None = None) -> list[CaseRun]:
    run_dir = run_dir.resolve()
    meta = run_dir / "run.json"  # runs/adhoc (cases made with `b221 new`) has none: its cases are its folders
    all_ids = json.loads(meta.read_text(encoding="utf-8"))["ids"] if meta.exists() else sorted(p.parent.name for p in run_dir.glob("*/case.json"))
    ids = only or all_ids
    (run_dir / LOGS).mkdir(exist_ok=True)
    started = datetime.now().isoformat()
    # The first case runs alone: it writes the shared system prompt into the API's cache, and the rest read it from there.
    first = [solve_case(run_dir / ids[0], model, effort, timeout)]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = first + list(pool.map(lambda cid: solve_case(run_dir / cid, model, effort, timeout), ids[1:]))
    claude_version = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
    path = run_dir / LOGS / "solve.json"
    cases = {r.id: asdict(r) for r in results}
    if only and path.exists():  # a partial re-solve keeps the other cases' records
        cases = {c["id"]: c for c in json.loads(path.read_text(encoding="utf-8"))["cases"]} | cases
    summary = {
        "runner": "claude -p", "agent": AGENT, "claude_version": claude_version,
        "model_requested": model, "effort": effort, "jobs": jobs, "started": started,
        "finished": datetime.now().isoformat(), "cases": [cases[cid] for cid in all_ids if cid in cases],
    }
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return results


def render(results: list[CaseRun]) -> str:
    lines = ["| case | gate | attempts | model | minutes | tokens in/out | cost $ | leaks |", "|---|---|---|---|---|---|---|---|"]
    for r in results:
        a = r.attempts
        leaks = sum(len(x.leaks) for x in a)
        lines.append(
            f"| {r.id} | {'PASS' if r.gate_ok else 'FAIL'} | {len(a)} | {a[-1].model or '-'} "
            f"| {sum(x.seconds for x in a) / 60:.1f} | {sum(x.input_tokens for x in a)}/{sum(x.output_tokens for x in a)} "
            f"| {sum(x.cost_usd for x in a):.2f} | {leaks or ''} |"
        )
    return "\n".join(lines)
