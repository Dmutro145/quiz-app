from locust import HttpUser, task, between

class StudentUser(HttpUser):
    wait_time = between(1, 3)
    host = "http://127.0.0.1:8000"

    @task
    def view_homepage(self):
        # Просто імітуємо відкриття головної сторінки
        self.client.get("/")