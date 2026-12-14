from concurrent.futures import ThreadPoolExecutor
import unittest

from tests.postgres import isolated_pool
from app.repositories.conversations import ConversationStore

from app.repositories.accounts import AccountError, AccountStore
from app.services.accounts import account_request


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.deliveries = []
        self.store = AccountStore(isolated_pool(self),
                                  reset_mailer=lambda email, token: self.deliveries.append((email, token)))
        self.credentials = {"email": "AN@example.org", "password": "nhung-ngay-nang-1"}
        status, self.session = self.request("POST", "/auth/register", self.credentials)
        self.assertEqual(status, 201)
        self.token = self.session["token"]

    def request(self, method, path, body=None, token=None):
        return account_request(self.store, method, path, body, token)

    def denied(self, status, method, path, body=None, token=None):
        with self.assertRaises(AccountError) as caught:
            self.request(method, path, body, token)
        self.assertEqual(caught.exception.status, status)

    def test_guest_and_account_isolation(self):
        _, second = self.request("POST", "/auth/register", {"email": "bao@example.org", "password": "khach-hang-2"})
        other_token = second["token"]
        self.denied(401, "GET", "/trips")
        with self.assertRaises(AccountError):
            self.store.user_for_token("expired-session")
        body = {"title": "Hai ngày ở Sài Gòn", "plan": {"days": [{"day": 1, "events": []}]}}
        _, saved = self.request("POST", "/trips", body, self.token)
        trip_path = "/trips/" + saved["trip"]["id"]
        self.assertEqual(self.request("GET", "/trips", token=other_token), (200, {"trips": []}))
        self.denied(404, "GET", trip_path, token=other_token)
        self.denied(404, "DELETE", trip_path, token=other_token)
        self.assertEqual(self.request("GET", trip_path, token=self.token)[1]["trip"]["plan"], body["plan"])
        revised = {"plan": {"days": [{"day": 1, "events": [{"poi_id": "replacement"}]}]}}
        self.denied(404, "PATCH", trip_path, revised, other_token)
        self.request("PATCH", trip_path, revised, self.token)
        updated = self.request("GET", trip_path, token=self.token)[1]["trip"]
        self.assertEqual(updated["plan"]["days"][0]["events"], [{"_id": "replacement"}])
        self.assertEqual(updated["id"], saved["trip"]["id"])
        self.request("DELETE", trip_path, token=self.token)
        self.denied(404, "GET", trip_path, token=self.token)

    def test_account_validation_login_and_logout(self):
        self.assertEqual(self.session["user"]["email"], "an@example.org")
        self.denied(409, "POST", "/auth/register", self.credentials)
        self.denied(400, "POST", "/auth/register", {"email": "incomplete", "password": "123456789"})
        self.denied(401, "POST", "/auth/login", {**self.credentials, "password": "wrongpassword"})
        _, login = self.request("POST", "/auth/login", self.credentials)
        self.request("POST", "/auth/logout", token=self.token)
        self.denied(401, "GET", "/me", token=self.token)
        self.assertEqual(self.store.user_for_token(login["token"]), login["user"])
        self.assertEqual(set(login["user"]), {"id", "email"})

    def test_old_preferences_are_no_longer_available(self):
        with self.store.connection() as db:
            db.exec_driver_sql("""CREATE TABLE account_preferences (owner TEXT, key TEXT, value TEXT)""")
            db.exec_driver_sql("INSERT INTO account_preferences VALUES (%s,%s,%s)",
                       (self.session["user"]["id"], "budget", "150000"))
        self.assertIsNone(self.request("GET", "/preferences", token=self.token))
        self.assertIsNone(self.request("PUT", "/preferences/budget", {"value": "200000"}, self.token))
        self.denied(405, "PATCH", "/me", {"personalization_enabled": True}, self.token)
        self.assertEqual(self.request("GET", "/me", token=self.token), (200, {"user": self.session["user"]}))
        with self.store.connection() as db:
            self.assertEqual(db.exec_driver_sql("SELECT value FROM account_preferences").fetchone()[0], "150000")

    def test_retry_of_same_source_creates_one_trip_per_account(self):
        body = {"title": "Lịch từ một lượt hỏi", "plan": {"days": [1]}, "source_key": "job_task_1"}

        def save(_):
            return self.request("POST", "/trips", body, self.token)

        with ThreadPoolExecutor(max_workers=2) as threads:
            results = list(threads.map(save, range(2)))
        self.assertEqual(sorted(status for status, _ in results), [200, 201])
        ids = {result["trip"]["id"] for _, result in results}
        self.assertEqual(len(ids), 1)
        trip_id = ids.pop()
        trips = self.request("GET", "/trips", token=self.token)[1]["trips"]
        self.assertEqual([(trip["id"], trip["source_key"]) for trip in trips], [(trip_id, body["source_key"])])
        _, other = self.request("POST", "/auth/register", {"email": "bao@example.org", "password": "khach-hang-2"})
        self.assertEqual(self.request("POST", "/trips", body, other["token"])[0], 201)
        self.request("DELETE", f"/trips/{trip_id}", token=self.token)
        status, saved = self.request("POST", "/trips", body, self.token)
        self.assertEqual(status, 201)
        self.assertNotEqual(saved["trip"]["id"], trip_id)

    def test_legacy_trip_without_source_remains_accessible_and_deletable(self):
        store = self.store
        with store.connection() as db:
            db.exec_driver_sql("INSERT INTO account_users VALUES (%s,%s,%s,%s)",
                               ("legacy-owner", "legacy@example.org", b"salt", b"digest"))
            db.exec_driver_sql("""INSERT INTO account_trips (id, owner, title, plan, created_at)
                VALUES ('legacy-id','legacy-owner','Lịch cũ','{"days":[1]}','2026-12-01')""")
            db.exec_driver_sql("""INSERT INTO chat_conversations VALUES
                ('chat','legacy-owner','Lịch sử','2026-12-01','2026-12-01')""")
            db.exec_driver_sql("""INSERT INTO chat_turns (job_id, conversation_id, status, payload)
                VALUES ('first','chat','completed','{"id":"first","tasks":[]}')""")
        chats = ConversationStore(store)
        chats.start_turn("legacy-owner", "chat", "first", {"id": "next", "status": "queued"})
        self.assertEqual([t["id"] for t in chats.read("legacy-owner", "chat")["turns"]], ["first", "next"])
        with store.connection() as db:
            token = store._new_session(db, "legacy-owner")
        self.assertEqual(account_request(store, "GET", "/trips/legacy-id", None, token)[1]["trip"]["plan"],
                         {"days": [1]})
        self.assertEqual(account_request(store, "DELETE", "/trips/legacy-id", None, token)[0], 200)

    def test_reset_is_single_use_revokes_every_session_and_keeps_trips(self):
        _, login = self.request("POST", "/auth/login", self.credentials)
        self.request("POST", "/trips", {"title": "Lịch riêng", "plan": {"days": [1]}}, self.token)
        accepted = self.request("POST", "/auth/forgot", {"email": "absent@example.org"})
        self.assertEqual(accepted, self.request("POST", "/auth/forgot", {"email": self.credentials["email"]}))
        self.assertEqual(len(self.deliveries), 1)
        email, reset_token = self.deliveries[0]
        self.assertNotIn(reset_token, str(accepted))
        self.assertEqual(email, "an@example.org")
        reset = {"token": reset_token, "password": "mat-khau-moi-123"}
        def use_reset(_):
            try:
                return self.request("POST", "/auth/reset", reset)[0]
            except AccountError as exc:
                return exc.status
        with ThreadPoolExecutor(max_workers=2) as threads:
            self.assertEqual(sorted(threads.map(use_reset, range(2))), [200, 400])
        for session in [self.token, login["token"]]:
            self.denied(401, "GET", "/me", token=session)
        self.denied(401, "POST", "/auth/login", self.credentials)
        _, renewed = self.request("POST", "/auth/login", {"email": email, "password": reset["password"]})
        self.assertEqual(self.request("GET", "/trips", token=renewed["token"])[1]["trips"][0]["title"], "Lịch riêng")

    def test_request_limiter_and_expiry(self):
        for _ in range(3):
            self.request("POST", "/auth/forgot", {"email": self.credentials["email"]})
        self.denied(429, "POST", "/auth/forgot", {"email": self.credentials["email"]})
        with self.store.connection() as db:
            db.exec_driver_sql("UPDATE account_resets SET expires=0")
            db.exec_driver_sql("UPDATE account_sessions SET expires=0")
        self.denied(401, "GET", "/me", token=self.token)
        self.denied(400, "POST", "/auth/reset", {"token": self.deliveries[0][1], "password": "new-password"})
