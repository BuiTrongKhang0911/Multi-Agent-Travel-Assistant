import json
from time import monotonic, sleep
import unittest

from tests.postgres import isolated_pool

from fastapi.testclient import TestClient

from app.main import create_app


class BackendApiTests(unittest.TestCase):
    def test_legacy_profile_is_ignored_and_chat_keeps_explicit_context(self):
        cases = []

        def runner(case, update):
            cases.append(case)
            return {"status": "completed", "answer": "Đã nhận yêu cầu.", "tasks": []}

        app = create_app(engine=isolated_pool(self), runner=runner)
        with TestClient(app) as client:
            health = client.get("/health")
            self.assertEqual(health.json(), {"status": "ok"})
            self.assertEqual(health.headers["cache-control"], "no-store")
            registration = client.post("/auth/register", json={
                "email": "traveler@example.org", "password": "lich-trinh-123",
            })
            self.assertEqual(registration.status_code, 201)
            session = registration.json()
            headers = {"Authorization": f"Bearer {session['token']}"}
            self.assertEqual(client.get("/me", headers=headers).json()["user"], session["user"])
            with app.state.accounts.connection() as db:
                db.exec_driver_sql("CREATE TABLE account_preferences (owner TEXT, key TEXT, value TEXT)")
                db.exec_driver_sql("INSERT INTO account_preferences VALUES (%s,%s,%s)",
                           (session["user"]["id"], "budget", "9999999"))
            self.assertEqual(client.get("/preferences", headers=headers).status_code, 404)

            query = "Lập lịch đi chậm với ngân sách 2 triệu."
            first = client.post("/jobs", headers=headers, json={"query": query})
            self.assertEqual(first.status_code, 202)
            job_id = self.wait_for_job(client, headers, first.json()["id"])["id"]
            saved_chat = client.post("/conversations", headers=headers, json={"job_id": job_id})
            self.assertEqual(saved_chat.status_code, 200)
            conversation_id = saved_chat.json()["conversation"]["id"]
            follow_up = client.post("/jobs", headers=headers, json={
                "query": "Chuyển sang Chủ nhật.",
                "parent_id": job_id,
                "conversation_id": conversation_id,
            })
            self.assertEqual(follow_up.status_code, 202)
            self.wait_for_job(client, headers, follow_up.json()["id"])
            self.assertEqual(cases[0]["router_context"], {})
            history = json.loads(cases[1]["router_context"]["previous_turn"])
            self.assertEqual(history["question"], query)
            self.assertNotIn("confirmed_preferences", cases[1]["router_context"])

            trip = client.post("/trips", headers=headers, json={"title": "Lịch mẫu", "plan": {"days": [1]}})
            self.assertEqual(trip.status_code, 201)
            trip_id = trip.json()["trip"]["id"]
            self.assertEqual(client.get(f"/trips/{trip_id}", headers=headers).status_code, 200)

    def wait_for_job(self, client, headers, job_id):
        deadline = monotonic() + 3
        while monotonic() < deadline:
            response = client.get(f"/jobs/{job_id}", headers=headers)
            self.assertEqual(response.status_code, 200)
            job = response.json()
            if job["status"] == "completed":
                return job
            sleep(.01)
        self.fail("Job did not finish")
