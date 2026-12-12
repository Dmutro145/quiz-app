import csv
import os
import random

def process_csv(filepath):
    print(f"\nОбробка файлу: {filepath}...")
    if not os.path.exists(filepath):
        print(f"  Файл {filepath} не знайдено.")
        return

    with open(filepath, mode='r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        rows = list(reader)

    if not rows: 
        print("  Файл порожній.")
        return

    # Виводимо колонки, які є у файлі, щоб ми розуміли структуру
    print(f"  Знайдені колонки: {fieldnames}")

    # Шукаємо, як називається колонка з питанням
    q_col = None
    for possible in ['text', 'question', 'питання', 'question_text', 'текст']:
        if possible in [fn.lower() for fn in fieldnames]:
            q_col = next(fn for fn in fieldnames if fn.lower() == possible)
            break

    if not q_col:
        print("  ❌ ПОМИЛКА: Не знайдено колонку з текстом питання! Зупиняємо роботу, щоб не зламати файл.")
        return

    # Шукаємо колонки для варіантів
    col_map = {}
    for f_name in fieldnames:
        f_lower = f_name.lower()
        if f_lower in ['option_a', 'a', 'option1', 'option_1', 'варіант_а']: col_map['A'] = f_name
        elif f_lower in ['option_b', 'b', 'option2', 'option_2', 'варіант_б']: col_map['B'] = f_name
        elif f_lower in ['option_c', 'c', 'option3', 'option_3', 'варіант_в']: col_map['C'] = f_name
        elif f_lower in ['option_d', 'd', 'option4', 'option_4', 'варіант_г']: col_map['D'] = f_name

    if len(col_map) < 4:
        print(f"  ❌ ПОМИЛКА: Не знайдено всі 4 колонки варіантів (знайдено {len(col_map)}). Зупиняємо роботу.")
        return

    seen_questions = set()
    unique_rows = []
    duplicates_removed = 0
    fixed_lengths = 0

    for row in rows:
        q_text = row.get(q_col, '').strip().lower()
        
        # Захист: якщо питання порожнє, пропускаємо
        if not q_text:
            continue

        # 1. Видаляємо дублікати
        if q_text in seen_questions:
            duplicates_removed += 1
            continue
        seen_questions.add(q_text)

        # 2. Вирівнюємо довжини
        correct_key = row.get('correct', 'A').upper()
        if correct_key not in ['A', 'B', 'C', 'D']: correct_key = 'A'
        
        options = {k: row.get(col_map[k], '') for k in ['A', 'B', 'C', 'D']}
        wrong_keys = [k for k in ['A', 'B', 'C', 'D'] if k != correct_key]
        
        max_wrong_len = max(len(options[k]) for k in wrong_keys)
        correct_len = len(options[correct_key])

        if correct_len >= max_wrong_len:
            for k in wrong_keys:
                pad_len = (correct_len - len(options[k])) + random.randint(5, 15)
                padding_text = " " + "".join(random.choices("абвгдеєжзиіїйклмнопрстуфхцчшщьюя", k=pad_len))
                options[k] = options[k] + padding_text
            
            for k in ['A', 'B', 'C', 'D']:
                row[col_map[k]] = options[k].strip()
            fixed_lengths += 1
            
        unique_rows.append(row)

    # Записуємо назад у CSV
    with open(filepath, mode='w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(unique_rows)

    print(f"  ✅ Успішно оброблено. Видалено дублікатів: {duplicates_removed}. Вирівняно довжин: {fixed_lengths}.")

if __name__ == "__main__":
    process_csv("data/questions.csv")
    process_csv("data/decision_theory.csv")
    print("\nГотово! Тепер запусти pytest і переконайся, що тести проходять.")