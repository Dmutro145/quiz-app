import sqlite3
import statistics
from typing import Dict, Any

# Порогові значення
MIN_SEC_PER_QUESTION = 3.0      
MAX_BLUR_EVENTS = 3             
MAX_COPY_EVENTS = 1             

def calculate_risk(conn: sqlite3.Connection, token: str) -> Dict[str, Any]:
    """Аналізує часові характеристики та події для конкретної сесії."""
    
    answers = conn.execute(
        """SELECT issued_ts, answered_ts FROM test_answers 
           WHERE token = ? AND answered_ts IS NOT NULL 
           ORDER BY id""", (token,)
    ).fetchall()

    if not answers:
        return {"risk_level": "Unknown", "score": 0, "reasons": ["Немає даних для аналізу"]}

    intervals = [a["answered_ts"] - a["issued_ts"] for a in answers]
    total_time = sum(intervals)
    avg_time = total_time / len(intervals)
    min_time = min(intervals)
    
    # Отримуємо підозрілі події
    events = conn.execute(
        "SELECT event_type, COUNT(*) as count FROM test_events WHERE token = ? GROUP BY event_type", 
        (token,)
    ).fetchall()
    event_counts = {e["event_type"]: e["count"] for e in events}
    
    blur_count = event_counts.get("blur", 0) + event_counts.get("hidden", 0)
    copy_count = event_counts.get("copy", 0) + event_counts.get("paste", 0)
    
    presence_ok = event_counts.get("presence_ok", 0)
    presence_missed = event_counts.get("presence_missed", 0)

    reasons = []
    score = 0  # <--- ВАЖЛИВО: ініціалізація змінної score

    # 1. Аналіз швидкості (базовий)
    if avg_time < MIN_SEC_PER_QUESTION:
        reasons.append(f"Аномально висока швидкість: {avg_time:.1f} сек/питання (поріг < {MIN_SEC_PER_QUESTION})")
        score += 50
    elif min_time < 1.0 and len(intervals) > 3:
        reasons.append(f"Занадто швидка відповідь на деякі питання: {min_time:.1f} сек.")
        score += 20

    # 2. Аналіз рівномірності (однакові інтервали - ознака бота)
    if len(intervals) >= 5:
        stdev = statistics.stdev(intervals)
        if stdev < 0.5:
            reasons.append(f"Підозріло рівномірні інтервали між відповідями (StDev: {stdev:.2f} с)")
            score += 40

    # 3. Різке збільшення швидкості в 5 разів
    if len(intervals) >= 6:
        mid = len(intervals) // 2
        first_half_avg = sum(intervals[:mid]) / mid
        second_half_avg = sum(intervals[mid:]) / (len(intervals) - mid)
        if second_half_avg > 0 and (first_half_avg / second_half_avg) >= 5.0:
            reasons.append("Різке збільшення швидкості відповідей у 5+ разів (можливе підключення ШІ)")
            score += 30

    # 4. Загальний час 
    if total_time < 60 and len(intervals) >= 10:
        reasons.append(f"Тест пройдено підозріло швидко: {total_time:.0f} сек. (Високий ризик)")
        score += 40
    elif total_time < 240 and len(intervals) >= 10:
        reasons.append(f"Швидке проходження тесту: {total_time:.0f} сек. (Потребує аналізу)")
        score += 15

    # 5. Аналіз подій
    if blur_count > MAX_BLUR_EVENTS:
        reasons.append(f"Часті втрати фокусу вікна: {blur_count} разів")
        score += 30
    
    if copy_count >= MAX_COPY_EVENTS:
        reasons.append(f"Зафіксовано спроби копіювання/вставки: {copy_count} разів")
        score += 40

    # 6. Аналіз присутності (Серверна перевірка)
    expected_checks = max(1, int(total_time // 180))
    if presence_ok < expected_checks or presence_missed > 0:
        reasons.append(f"Проблеми з присутністю: очікувалось {expected_checks} перевірок, підтверджено {presence_ok}, пропущено {presence_missed}")
        score += 50

    if score >= 60: risk_level = "High"
    elif score >= 30: risk_level = "Medium"
    else: risk_level = "Low"

    return {
        "token": token,
        "risk_level": risk_level,
        "score": min(score, 100),
        "metrics": {
            "questions_answered": len(intervals),
            "total_time_sec": round(total_time, 1),
            "avg_time_per_question_sec": round(avg_time, 1),
            "blur_events": blur_count,
            "copy_events": copy_count
        },
        "reasons": reasons
    }