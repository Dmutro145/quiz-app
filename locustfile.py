from locust import HttpUser, task, between
import random

class RealStudentUser(HttpUser):
    wait_time = between(1, 2)
    host = "http://127.0.0.1:8000"

    def on_start(self):
        self.current_question = None
        
        # 1. Створюємо унікального студента (оскільки пароль викладача не потрібен)
        self.login_name = f"load_{random.randint(1, 100000)}"
        
        res = self.client.post("/api/teacher/students", json={
            "login": self.login_name, "full_name": "Тест Навантаження", "group_name": "LOAD"
        }, name="/api/teacher/students")
        
        if res.status_code == 200:
            generated_password = res.json().get("password")
            
            # 2. Логінимось як студент
            login_res = self.client.post(
                "/api/student/login",
                json={"login": self.login_name, "password": generated_password},
                name="/api/student/login",
            )
            
            if login_res.status_code == 200:
                # 3. Стартуємо тест
                response = self.client.post(
                    "/api/tests/start",
                    json={"lecture_id": 1, "limit": 5},
                    name="/api/tests/start",
                )
                if response.status_code == 200:
                    self.test_data = response.json()
                    self.token = self.test_data["token"]
                    self.current_question = self.test_data["question"]
                else:
                    print(f"❌ Помилка старту тесту: {response.status_code}")
            else:
                print(f"❌ Помилка входу студента: {login_res.status_code}")
        else:
            print(f"❌ Помилка створення студента: {res.status_code}")

    @task
    def play_test(self):
        if not self.current_question:
            return

        # Відповідаємо на питання
        response = self.client.post(f"/api/tests/{self.token}/answer", json={
            "question_id": self.current_question["id"],
            "selected_option": "A"
        }, name="/api/tests/{token}/answer")
        
        if response.status_code == 200:
            data = response.json()
            self.current_question = data.get("question")
            
            # Якщо питань більше немає - завершуємо тест
            if not self.current_question:
                self.client.post(
                    f"/api/tests/{self.token}/finish",
                    name="/api/tests/{token}/finish",
                )
                # Замість того, щоб "вбивати" користувача, ми просто чекаємо, 
                # поки Locust сам не завершить тест
                self.current_question = None 