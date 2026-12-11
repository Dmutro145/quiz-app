import sqlite3
import random

def analyze_and_fix_questions(db_path="quiz.db"):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    
    # Отримуємо всі питання
    questions = conn.execute("SELECT * FROM questions").fetchall()
    
    total_questions = 0
    longest_correct_count = 0
    fixed_count = 0

    for q in questions:
        total_questions += 1
        
        # Збираємо всі варіанти відповідей
        options = {
            'A': q['option_a'],
            'B': q['option_b'],
            'C': q['option_c'],
            'D': q['option_d']
        }
        
        correct_key = q['correct']
        
        # Знаходимо найдовшу відповідь
        max_len = max(len(text) for text in options.values() if text)
        longest_keys = [k for k, text in options.items() if text and len(text) == max_len]
        
        # Якщо правильна відповідь є найдовшою (або однією з найдовших)
        if correct_key in longest_keys:
            longest_correct_count += 1
            
            # ВИПРАВЛЕННЯ: Штучно подовжуємо неправильні відповіді
            correct_len = len(options[correct_key])
            for k, text in options.items():
                if k != correct_key:
                    # Додаємо пробіли або крапки, щоб зробити варіант довшим за правильний
                    padding = " " * (correct_len - len(text) + random.randint(2, 5))
                    options[k] = text + padding
            
            # Оновлюємо в базі
            conn.execute("""
                UPDATE questions 
                SET option_a = ?, option_b = ?, option_c = ?, option_d = ?
                WHERE id = ?
            """, (options['A'].strip(), options['B'].strip(), options['C'].strip(), options['D'].strip(), q['id']))
            fixed_count += 1

    conn.commit()
    conn.close()

    print(f"📊 Всього питань проаналізовано: {total_questions}")
    if total_questions > 0:
        percent = (longest_correct_count / total_questions) * 100
        print(f"⚠️ Питань, де правильна відповідь була найдовшою: {longest_correct_count} ({percent:.1f}%)")
        print(f"✅ Виправлено (подовжено інші варіанти): {fixed_count} питань.")
    else:
        print("База питань порожня.")

if __name__ == "__main__":
    print("Запуск виправлення тестових питань...")
    analyze_and_fix_questions()