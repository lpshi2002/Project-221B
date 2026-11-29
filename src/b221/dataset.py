"""Puzzle datasets: download and load. Both live in the git-ignored ``data/`` directory.

``td`` — True Detective (Del & Fishel, 2023). The puzzles come from
5minutemystery.com and may only be used for academic research.

``musr`` — the murder-mystery split of MuSR (Sprague et al., ICLR 2024): 250
synthetic stories of about 900 words with two suspects each, CC-BY-4.0. A
second source to check that the procedure is not fitted to True Detective.
"""

import ast
import csv
import io
import re
import string
import urllib.request
import zipfile
from dataclasses import dataclass

from . import ROOT

DATA_URL = "https://github.com/TartuNLP/true-detective/raw/main/data/data.zip"
DATA_DIR = ROOT / "data" / "true-detective"
CSV_PATH = DATA_DIR / "detective-puzzles.csv"
TD_QUESTION = "The story ends with a mystery. Which option answers it?"

MUSR_URL = "https://huggingface.co/datasets/TAUR-Lab/MuSR/resolve/main/murder_mystery.csv"
MUSR_PATH = ROOT / "data" / "musr" / "murder_mystery.csv"

PATHS = {"td": CSV_PATH, "musr": MUSR_PATH}

_OPTION = re.compile(r"\(([a-z])\)\s*(.+?)\s*(?=;\s*\([a-z]\)|$)")


@dataclass(frozen=True)
class Puzzle:
    id: str
    title: str
    text: str
    options: dict[str, str]  # letter -> option text
    answer: str  # option letter
    outcome: str = ""  # golden explanation from the original author
    solve_rate: float | None = None  # % of human attempts that were correct; None if the dataset has no per-puzzle figure
    attempts: int = 0
    question: str = TD_QUESTION


def fetch(name: str = "td") -> None:
    path = PATHS[name]
    path.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(MUSR_URL if name == "musr" else DATA_URL, timeout=60) as resp:
        payload = resp.read()
    if name == "musr":
        path.write_bytes(payload)
    else:
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            path.write_bytes(zf.read("data/detective-puzzles.csv"))


def parse_options(raw: str) -> dict[str, str]:
    return {letter: text for letter, text in _OPTION.findall(raw.strip())}


def load(name: str = "td") -> list[Puzzle]:
    if not PATHS[name].exists():
        raise FileNotFoundError(f"{PATHS[name]} not found — run `uv run b221 fetch --dataset {name}` first")
    return _load_musr() if name == "musr" else _load_td()


def _load_td() -> list[Puzzle]:
    puzzles = []
    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        for i, row in enumerate(csv.DictReader(f)):
            options = parse_options(row["answer_options"])
            answer = re.match(r"\s*\(([a-z])\)", row["answer"])
            if not answer or answer.group(1) not in options:
                raise ValueError(f"row {i}: answer {row['answer']!r} not among options")
            puzzles.append(
                Puzzle(
                    id=f"td-{i:03d}",
                    title=row["case_name"].strip(),
                    text=row["mystery_text"].strip(),
                    options=options,
                    answer=answer.group(1),
                    outcome=row["outcome"].strip(),
                    solve_rate=float(row["solve_rate"]),
                    attempts=int(row["attempts"]),
                )
            )
    return puzzles


def _load_musr() -> list[Puzzle]:
    puzzles = []
    with MUSR_PATH.open(newline="", encoding="utf-8") as f:
        for i, row in enumerate(csv.DictReader(f)):
            options = dict(zip(string.ascii_lowercase, ast.literal_eval(row["choices"])))
            answer = string.ascii_lowercase[int(row["answer_index"])]
            if options.get(answer) != row["answer_choice"]:
                raise ValueError(f"row {i}: answer {row['answer_choice']!r} not at index {row['answer_index']}")
            puzzles.append(
                Puzzle(
                    id=f"musr-{i:03d}",
                    title=f"MuSR murder mystery {i:03d}",
                    text=row["narrative"].strip(),
                    options=options,
                    answer=answer,
                    question=row["question"].strip(),
                )
            )
    return puzzles


def by_id() -> dict[str, Puzzle]:
    """Every puzzle of every fetched dataset; the ID prefix (td-, musr-) keeps them apart."""
    fetched = [name for name, path in PATHS.items() if path.exists()]
    if not fetched:
        raise FileNotFoundError("no dataset under data/ — run `uv run b221 fetch` first")
    return {p.id: p for name in fetched for p in load(name)}
