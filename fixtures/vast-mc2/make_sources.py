"""Build the sources of the VAST Challenge 2014 MC2 case from the downloaded originals.

The data is not in this repository (see results/ for where it came from). Put the four CSV files of the 2014
"MC2 Dataset" under data/vast2021/orig2014/x2/ and run:

    python3 fixtures/vast-mc2/make_sources.py <output dir>
    uv run b221 new vast-mc2 --sources <output dir> --open --question "..."

The card files are Windows-1252; the case file reads UTF-8, so they are re-encoded. Nothing else is changed.
"""
import shutil
import sys
from pathlib import Path

here = Path(__file__).parent
data = here.parents[1] / "data" / "vast2021" / "orig2014" / "x2"
out = Path(sys.argv[1])
(out / "records").mkdir(parents=True)
shutil.copyfile(here / "brief.md", out / "brief.md")
for name in ("car-assignments.csv", "gps.csv", "cc_data.csv", "loyalty_data.csv"):
    (out / "records" / name).write_bytes((data / name).read_bytes().decode("cp1252").encode("utf-8"))
