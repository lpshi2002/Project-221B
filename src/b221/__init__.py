"""221B — evidence-first detective reasoning harness."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "runs"
SKILL = ROOT / ".agents" / "skills" / "221b-investigate" / "SKILL.md"  # the reasoning procedure detectives follow
