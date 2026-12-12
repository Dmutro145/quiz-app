# Quiz App

## Змінні середовища

Створіть файл `.env` у корені проєкту:

```env
TEACHER_PASSWORD=admin
APPS_SCRIPT_URL=your_script_url
```

## Запуск (Windows)

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --env-file .env
```

## Запуск (Linux/macOS)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --env-file .env
```

## Тестування

```bash
pytest
pytest --cov=.
```

## Навантажувальне тестування (Locust)

```bash
locust -f locustfile.py --host=http://127.0.0.1:8000
```
