import csv
import os
import re
import random

def process_csv(filepath):
    if not os.path.exists(filepath): return
    with open(filepath, mode='r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        rows = list(reader)

    if not rows: return

    # Додаємо difficulty для questions.csv, якщо його немає
    if 'difficulty' not in fieldnames:
        fieldnames.append('difficulty')
        for row in rows:
            row['difficulty'] = str(random.randint(1, 3))

    col_map = {}
    for f_name in fieldnames:
        f_lower = f_name.lower()
        if f_lower in ['option_a', 'a']: col_map['A'] = f_name
        elif f_lower in ['option_b', 'b']: col_map['B'] = f_name
        elif f_lower in ['option_c', 'c']: col_map['C'] = f_name
        elif f_lower in ['option_d', 'd']: col_map['D'] = f_name

    for row in rows:
        for k in ['A', 'B', 'C', 'D']:
            if k in col_map:
                val = row[col_map[k]]
                # 1. Видаляємо крапки в кінці
                val = re.sub(r'\.+$', '', val)
                # 2. Видаляємо довгі випадкові літери в кінці (більше 8 символів без пробілів)
                val = re.sub(r'\s+[а-яіїєґ]{8,}$', '', val)
                row[col_map[k]] = val.strip()

    with open(filepath, mode='w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Очищено та оновлено: {filepath}")

process_csv("data/questions.csv")
process_csv("data/decision_theory.csv")