"""Write a variant of the harbor-m sources where the decisive rows are buried in the large tables.

In harbor-m the night of 14 March has its own small tables. Here the two weeks before it and that night are
one calls table and one access table, as records usually arrive. key.json applies unchanged.

    python3 fixtures/harbor-m/make_merged.py <output dir>
"""
import shutil
import sys
from pathlib import Path

src, out = Path(__file__).parent / "sources", Path(sys.argv[1])
shutil.copytree(src, out)
for name in ("calls", "access"):
    early, night = out / "records" / f"{name}_0301_0313.csv", out / "records" / f"{name}.csv"
    night.write_text(early.read_text(encoding="utf-8") + night.read_text(encoding="utf-8").split("\n", 1)[1], encoding="utf-8")
    early.unlink()


def edit(path, old, new):
    text = (out / path).read_text(encoding="utf-8")
    assert old in text, (path, old)
    (out / path).write_text(text.replace(old, new), encoding="utf-8")


edit("incident_report.txt", "3월 14일 통화 내역은 records/calls.csv에 있다", "3월 1일부터 14일까지의 통화 내역은 records/calls.csv에 있다")
edit("incident_report.txt", "출입 기록 전체는 records/access.csv에 있다", "3월 1일 이후의 출입 기록 전체는 records/access.csv에 있다")
(out / "documents" / "evidence_index.txt").write_text(
    "추가 확보 자료 목록 — 2026-03-18\n"
    "1. records/card_corporate.csv\n"
    "3월 1일부터 15일까지의 법인 카드 사용 내역. 열: 일시, 카드 끝 네 자리, 사용자, 가맹점, 금액.\n"
    "2. 진술 조서 12건(statements 폴더)과 문서 7건(documents 폴더).\n", encoding="utf-8")
