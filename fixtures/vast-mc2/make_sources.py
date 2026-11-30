"""Build the sources of the VAST Challenge 2014 MC2 case from the downloaded originals.

The data is not in this repository (see results/ for where it came from). Put the four CSV files of the 2014
"MC2 Dataset" under data/vast2021/orig2014/x2/ and run:

    python3 fixtures/vast-mc2/make_sources.py <output dir>
    uv run b221 new vast-mc2 --sources <output dir> --open --question "..."

The card files are Windows-1252; the case file reads UTF-8, so they are re-encoded.
The street network (Geospatial/Abila.kml, one line per street segment) becomes a table, so that a coordinate can be
given a street name. The tourist map is copied as it is. Pass --no-map to leave both out (the first run had neither).
"""
import csv
import re
import shutil
import sys
from pathlib import Path

here = Path(__file__).parent
data = here.parents[1] / "data" / "vast2021" / "orig2014" / "x2"
out, with_map = Path(sys.argv[1]), "--no-map" not in sys.argv
(out / "records").mkdir(parents=True)
brief = (here / "brief.md").read_text(encoding="utf-8")
if not with_map:  # the brief's map section describes files this variant does not have
    brief = re.sub(r"\n## 지도\n.*?(?=\n## )", "\n지도는 없다. 가게의 좌표는 주어지지 않으므로, 필요하면 결제 시각과 차량 위치를 맞춰 추정해야 한다.\n", brief, flags=re.S)
(out / "brief.md").write_text(brief, encoding="utf-8")
if with_map:
    (out / "map").mkdir()
    shutil.copyfile(data / "MC2-tourist.jpg", out / "map" / "tourist_map.jpg")
    kml = (data / "Geospatial" / "Abila.kml").read_text(encoding="utf-8")
    with (out / "records" / "streets.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["street", "from_number", "to_number", "lat_start", "lon_start", "lat_end", "lon_end", "points"])
        for mark in re.findall(r"<Placemark>(.*?)</Placemark>", kml, flags=re.S):
            tag = dict(re.findall(r'<SimpleData name="(\w+)">(.*?)</SimpleData>', mark))
            name = " ".join(filter(None, (tag.get(k, "").strip() for k in ("FEDIRP", "FENAME", "FETYPE", "FEDIRS"))))
            pts = [tuple(p.split(",")[:2]) for p in re.search(r"<coordinates>(.*?)</coordinates>", mark, flags=re.S).group(1).split()]
            if name and pts:  # unnamed segments are driveways and connectors
                w.writerow([name, tag.get("FRADDL", ""), tag.get("TOADDL", ""), pts[0][1], pts[0][0], pts[-1][1], pts[-1][0], len(pts)])
for name in ("car-assignments.csv", "gps.csv", "cc_data.csv", "loyalty_data.csv"):
    (out / "records" / name).write_bytes((data / name).read_bytes().decode("cp1252").encode("utf-8"))
