# Quiz App

Кросплатформний вебзастосунок для інтерактивного тестування студентів (FastAPI + SQLite).

## Запуск

```
python -m venv .venv
.venv\Scripts\activate        # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

База `quiz.db` створюється автоматично, питання завантажуються з `data/*.csv`.

## Тести

```
pytest
```

## Перевірка банку питань

```
python check_questions.py
```