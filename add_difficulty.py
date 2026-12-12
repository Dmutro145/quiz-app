import csv
import os

def add_difficulty(filepath):
    if not os.path.exists(filepath): return
    with open(filepath, mode='r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        rows = list(reader)

    if not rows: return

    if 'difficulty' not in fieldnames:
        fieldnames.append('difficulty')

    for i, row in enumerate(rows):
        # Розподіляємо складність по колу: 1, 2, 3, 1, 2, 3...
        row['difficulty'] = str((i % 3) + 1)

    with open(filepath, mode='w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Оновлено складність: {filepath}")

add_difficulty("data/questions.csv")
add_difficulty("data/decision_theory.csv")