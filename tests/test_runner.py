"""The transcript audit is the last line of blinding; a false negative silently invalidates a run."""

from b221.runner import audit


def _bash(cmd: str) -> dict:
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}}


def test_own_case_paths_pass():
    events = [_bash("ls /repo/runs/r1/td-010; cat runs/r1/td-010/case.json && uv run b221 validate runs/r1/td-010")]
    assert audit(events, "r1", "td-010") == []


def test_forbidden_paths_are_flagged():
    for cmd in ["cat runs/r1/td-011/verdict.json", "cat runs/r0/td-010/verdict.json", "head data/true-detective/x.csv",
                "grep answer results/a.md", "uv run python -c \"open('runs/r1/_logs/solve.json')\""]:
        assert audit([_bash(cmd)], "r1", "td-010"), cmd
