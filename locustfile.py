from locust import HttpUser, task, between
import random

class RealStudentUser(HttpUser):
    wait_time = between(1, 2)
    host = "http://127.0.0.1:8000"

    def on_start(self):
        self.current_question = None
        self.login_name = f"load_{random.randint(1, 100000)}"
        
        # Використовуємо Basic Auth (логін teacher, пароль admin)
        res = self.client.post(
            "/api/teacher/students", 
            auth=("teacher", "admin"), 
            json={"login": self.login_name, "full_name": "Тест Навантаження", "group_name": "LOAD"}
        )
        
        if res.status_code == 200:
            generated_password = res.json().get("password")
            login_res = self.client.post("/api/student/login", json={"login": self.login_name, "password": generated_password})
            
            if login_res.status_code == 200:
                response = self.client.post("/api/tests/start", json={"lecture_id": 1})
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

        response = self.client.post(f"/api/tests/{self.token}/answer", name="/api/tests/answer", json={
            "question_id": self.current_question["id"],
            "selected_option": "A"
        })
        
        if response.status_code == 200:
            data = response.json()
            self.current_question = data.get("question")
            
            if not self.current_question:
                self.client.post(f"/api/tests/{self.token}/finish", name="/api/tests/finish")
                self.current_question = None 