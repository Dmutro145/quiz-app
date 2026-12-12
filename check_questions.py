import csv

def check(filepath):
    with open(filepath, encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    
    issues = 0
    for row in rows:
        opts = [row.get('a', row.get('option_a', '')), row.get('b', row.get('option_b', '')),
                row.get('c', row.get('option_c', '')), row.get('d', row.get('option_d', ''))]
        correct_idx = ord(row.get('correct', 'A').upper()) - ord('A')
        
        # Перевірка на крапки
        if any('..' in o for o in opts):
            issues += 1
            continue
            
        # Перевірка на найдовшу/найкоротшу
        max_len = max(len(o) for o in opts)
        if len(opts[correct_idx]) == max_len:
            issues += 1

    print(f"{filepath}: {issues} проблемних питань з {len(rows)}")

check("data/questions.csv")
check("data/decision_theory.csv")