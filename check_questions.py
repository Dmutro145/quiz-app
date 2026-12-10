"""Перевірка банку питань: як часто правильна відповідь є найдовшою.

Запуск:  python check_questions.py
"""
import csv
import sys
from collections import defaultdict
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
LIMIT = 0.40  # допустима частка; при 4 варіантах випадково очікується ~25%


def main() -> int:
    stats = defaultdict(lambda: [0, 0])
    offenders = []
    for path in sorted(DATA_DIR.glob("*.csv")):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for n, row in enumerate(csv.DictReader(f), start=2):
                opts = {k: row[k].strip() for k in "abcd"}
                longest = max(opts, key=lambda k: len(opts[k]))
                correct = row["correct"].strip().lower()
                key = (path.name, row["lecture"])
                stats[key][1] += 1
                if longest == correct:
                    stats[key][0] += 1
                    offenders.append((path.name, n, row["question"][:60]))

    bad = False
    for (file, lecture), (hit, total) in stats.items():
        share = hit / total
        mark = "ПОГАНО" if share > LIMIT else "ok"
        bad |= share > LIMIT
        print(f"{mark:7} {file} | {lecture}: {hit}/{total} = {share:.0%}")

    if bad:
        print("\nПитання, де правильна відповідь найдовша (файл, рядок):")
        for file, n, text in offenders:
            print(f"  {file}:{n}  {text}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())