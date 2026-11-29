"""Generate the three large tables of the harbor-m fixture (seeded, so the output is reproducible).

The night of 14 March stays in the original records/calls.csv and records/access.csv. These tables cover the
days before it and follow each person's routine, so they hold no clue of their own: nobody's phone is near the
office late at night, B-104 is never used after hours, and only the facility contractor enters the switch room.

    python3 fixtures/harbor-m/make_tables.py
"""
import csv
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

OUT = Path(__file__).parent / "sources" / "records"
rnd = random.Random(221)
DAYS = [date(2026, 3, d) for d in range(1, 14)]
FIVE = ["010-5550-0100", "010-5550-0101", "010-5550-0102", "010-5550-0103", "010-5550-0104"]
OTHERS = ["010-5550-0141", "010-5550-0152", "010-5550-0158", "010-5550-0163", "010-5550-0166", "010-5550-0177", "010-5550-0183"]


def at(d, h, m):
    return datetime.combine(d, time(h, m))


def tower(number, t):
    weekday, mins = t.weekday() < 5, t.hour * 60 + t.minute
    if number.endswith("0100"):
        return "항만3" if weekday and 570 <= mins < 1080 else "신도시1"
    if number.endswith("0101"):
        if weekday and 530 <= mins < 1170:
            return "항만3"
        return "신도시2" if t.weekday() in (4, 5) and 1170 <= mins < 1320 else "신도시1"
    if number.endswith("0102"):
        on_site = t.date() >= date(2026, 3, 9) and mins >= 1135
        return "항만3" if on_site else "구도심4"
    if number.endswith("0103"):
        if t.weekday() < 6 and 520 <= mins < 1260:
            return "항만1" if rnd.random() < 0.2 else "항만3"
        return "신도시1"
    return "구도심4"


def calls():
    rows = set()
    for d in DAYS:
        for who in FIVE:
            for _ in range(rnd.randint(5, 9)):
                t = at(d, rnd.choice([8, 9, 10, 10, 11, 11, 12, 13, 13, 14, 15, 15, 16, 16, 17, 17, 18, 19, 20, 21, 22]), rnd.randint(0, 59))
                other = rnd.choice([n for n in FIVE if n != who]) if rnd.random() < 0.2 else rnd.choice(OTHERS)
                caller, callee = (who, other) if rnd.random() < 0.55 else (other, who)
                rows.add((t, caller, callee, rnd.randint(40, 620)))
        if d >= date(2026, 3, 9):  # the guard's nightly report to the control room
            rows.add((at(d, 21, rnd.randint(55, 59)), FIVE[2], "02-5550-0190", rnd.randint(150, 260)))
    out = []
    for t, caller, callee, dur in sorted(rows):
        out.append([t.strftime("%Y-%m-%d %H:%M"), caller, callee, dur,
                    tower(caller, t) if caller in FIVE else "", tower(callee, t) if callee in FIVE else ""])
    return ["start", "caller", "callee", "duration_sec", "caller_tower", "callee_tower"], out


def access():
    rows = []

    def add(d, h, m, door, badge, holder):
        rows.append((at(d, h, m) + timedelta(minutes=rnd.randint(0, 6)), door, badge, holder))

    def roam(d, badge, holder, n, first, last, doors=("정문", "후문")):
        for _ in range(n):
            add(d, rnd.randint(first, last), rnd.randint(0, 53), rnd.choice(doors), badge, holder)

    for d in DAYS:
        wd = d.weekday()
        add(d, 7, 0, "정문", "B-310", "서영숙")
        add(d, 7, 8, "재무실", "B-310", "서영숙")
        guard = ("B-200", "조성국") if d <= date(2026, 3, 8) else ("B-201", "문세라")
        for (h, m), door in zip([(18, 50), (21, 38), (22, 2), (22, 28), (23, 38)], ["정문", "재무실", "후문", "정문", "재무실"]):
            rows.append((at(d, h, m) + timedelta(minutes=rnd.randint(0, 4)), door, *guard))
        if wd < 5:
            add(d, 8, 46, "정문", "B-104", "강도윤")
            roam(d, "B-104", "강도윤", rnd.randint(3, 5), 9, 18, doors=("재무실",))
            roam(d, "B-104", "강도윤", rnd.randint(1, 2), 12, 17)
            add(d, 9, 25, "정문", "B-001", "윤재석")
            roam(d, "B-001", "윤재석", rnd.randint(0, 2), 12, 16, doors=("정문", "재무실"))
            for badge, holder, lo, hi in [("B-118", "최은비", 2, 5), ("B-112", "박민호", 2, 5), ("B-125", "정하람", 1, 3)]:
                add(d, 8, 52, "정문", badge, holder)
                roam(d, badge, holder, rnd.randint(lo, hi), 10, 17)
        if wd < 6:
            add(d, 8, 36, "정문", "B-131", "오태민")
            roam(d, "B-131", "오태민", rnd.randint(3, 6), 10, 19)
        if wd == 5:
            add(d, 9, 5, "정문", "B-112", "박민호")
            roam(d, "B-112", "박민호", 2, 10, 12)
        if d == date(2026, 3, 5):  # monthly facility check
            rows.append((at(d, 13, 55), "정문", "B-150", "시설 점검(외주)"))
            rows.append((at(d, 14, 2), "배전실", "B-150", "시설 점검(외주)"))
    return ["time", "door", "badge", "holder", "result"], [[t.strftime("%Y-%m-%d %H:%M"), door, badge, holder, "승인"] for t, door, badge, holder in sorted(rows)]


def cards():
    users = {"4410": ("강도윤", ["항만문구", "신한은행 항만지점 수수료", "항만우체국", "사무기기 렌탈"], (8000, 240000)),
             "4427": ("오태민", ["항만주유소", "항만주유소", "부두 세차장", "화물차 정비소"], (30000, 95000)),
             "4433": ("최은비", ["구도심 한식당", "항만 카페", "신도시 일식당", "고속도로 통행료"], (4500, 130000)),
             "4458": ("박민호", ["항만 철물점", "안전용품 상사", "항만 한식뷔페"], (9000, 180000))}
    rows = []
    for d in DAYS + [date(2026, 3, 14)]:
        if d.weekday() == 6:
            continue
        for last4, (holder, shops, (lo, hi)) in users.items():
            if d.weekday() == 5 and not (holder == "오태민" or (holder == "강도윤" and d.day == 14)):
                continue  # Saturdays: only dispatch works, plus the finance lead on the 14th (closing day)
            for _ in range(rnd.randint(0, 3)):
                t = at(d, rnd.randint(9, 18), rnd.randint(0, 59))
                rows.append((t, last4, holder, rnd.choice(shops), rnd.randrange(lo, hi, 100)))
    return ["time", "card_last4", "holder", "merchant", "amount"], [[t.strftime("%Y-%m-%d %H:%M"), *rest] for t, *rest in sorted(rows)]


for name, (header, rows) in {"calls_0301_0313.csv": calls(), "access_0301_0313.csv": access(), "card_corporate.csv": cards()}.items():
    with (OUT / name).open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([header, *rows])
    print(name, len(rows), "rows")
