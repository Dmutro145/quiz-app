import csv
import os
import random
import tempfile

def process_csv(filepath):
    print(f"Обробка файлу: {filepath}...")
    if not os.path.exists(filepath):
        print(f"  Файл {filepath} не знайдено, пропускаємо.")
        return

    with open(filepath, mode='r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"У файлі {filepath} немає заголовка CSV.")
        fieldnames = list(reader.fieldnames)
        rows = list(reader)

    if not rows:
        return

    # Додаємо колонку складності, якщо її немає
    difficulty_added = 'difficulty' not in fieldnames
    if difficulty_added:
        fieldnames.append('difficulty')
        for i, row in enumerate(rows):
            # Розподіляємо складність: 1 - легко, 2 - середньо, 3 - складно
            row['difficulty'] = random.choice(['1', '2', '2', '3'])

    seen_questions = set()
    unique_rows = []
    duplicates_removed = 0
    fixed_lengths = 0

    for row in rows:
        q_text = row.get('question', '').strip().lower()
        
        # 1. Видаляємо дублікати
        if q_text in seen_questions:
            duplicates_removed += 1
            continue
        seen_questions.add(q_text)

        # 2. Вирівнюємо довжини
        correct_key = row.get('correct', 'A').upper()
        options = {
            'A': row.get('a', ''),
            'B': row.get('b', ''),
            'C': row.get('c', ''),
            'D': row.get('d', '')
        }
        if correct_key not in options:
            raise ValueError(f"Невірна правильна відповідь '{correct_key}' у файлі {filepath}.")
        
        # Знаходимо індекси (A, B, C, D), які не є правильними
        wrong_keys = [k for k in ['A', 'B', 'C', 'D'] if k != correct_key]
        
        # Знаходимо найдовшу неправильну відповідь
        max_wrong_len = max(len(options[k]) for k in wrong_keys)
        correct_len = len(options[correct_key])

        # Якщо правильна відповідь довша або дорівнює найдовшій неправильній
        if correct_len >= max_wrong_len:
            # Штучно подовжуємо всі неправильні відповіді, додаючи пробіли в кінець.
            # (Фронтенд не робить .strip(), тому пробіли збережуться, але для надійності 
            # додамо крапки або тире, щоб візуально не було видно пустого місця)
            for k in wrong_keys:
                # Додаємо 10-20 символів, щоб точно перекрити довжину правильної
                pad_len = (correct_len - len(options[k])) + random.randint(5, 15)
                options[k] = options[k] + ("." * pad_len)
            
            row['a'] = options['A']
            row['b'] = options['B']
            row['c'] = options['C']
            row['d'] = options['D']
            fixed_lengths += 1
            
        unique_rows.append(row)

    # Спочатку записуємо тимчасовий файл, щоб помилка не пошкодила оригінал.
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w',
            encoding='utf-8',
            newline='',
            dir=os.path.dirname(os.path.abspath(filepath)),
            delete=False,
        ) as f:
            temp_path = f.name
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(unique_rows)
        os.replace(temp_path, filepath)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

    print(f"  Видалено дублікатів: {duplicates_removed}")
    print(f"  Виправлено довжину варіантів: {fixed_lengths}")
    if difficulty_added:
        print("  Додано колонку 'difficulty'.")

if __name__ == "__main__":
    process_csv("data/questions.csv")
    process_csv("data/decision_theory.csv")
    print("\nГотово! Тепер запусти сервер (uvicorn main:app --reload), щоб він перезаписав базу даних з оновлених CSV.")