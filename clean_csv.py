import csv
import os
import re

def clean_csv(filepath):
    if not os.path.exists(filepath): return
    with open(filepath, mode='r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        rows = list(reader)

    if not rows: return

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
                # Видаляємо крапки в кінці та випадкові літери
                val = re.sub(r'\.+$', '', val) # видаляє крапки
                val = re.sub(r'\s+[а-яіїєґ]{5,}$', '', val) # видаляє випадковий текст в кінці
                row[col_map[k]] = val.strip()

    with open(filepath, mode='w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Очищено: {filepath}")

clean_csv("data/questions.csv")
clean_csv("data/decision_theory.csv")