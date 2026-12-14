import json
import threading
import unittest

from tests.postgres import isolated_pool

from app.repositories.accounts import AccountError, AccountStore
from app.repositories.conversations import LIMIT, ConversationStore
from tests.test_travel import wait_for
from app.services.travel import TravelJobs


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.accounts = AccountStore(isolated_pool(self))
        self.store = ConversationStore(self.accounts)
        self.user = self.register("one@example.org")
        self.other = self.register("two@example.org")
        self.cases = []
        self.jobs = self.new_jobs()

    def register(self, email):
        return self.accounts.register({"email": email, "password": "test-mobile-chat-1"})["user"]["id"]

    def runner(self, case, update):
        self.cases.append(case)
        plan = {"days": [{"day": 1, "events": [{"name": "Dinh Độc Lập"}]}]}
        task = {"id":"planning", "request":case["query"], "status":"completed", "choices":[], "plan":plan}
        return {"status":"completed", "answer":"Ghé Dinh Độc Lập.", "tasks":[task]}

    def new_jobs(self, runner=None):
        jobs = TravelJobs(runner or self.runner, conversations=self.store)
        self.addCleanup(jobs.close)
        return jobs

    def submit(self, query, owner=None, **options):
        identity = "user:" + (owner or self.user)
        job = self.jobs.submit(identity, query, **options)
        return wait_for(self.jobs, identity, job["id"])

    def test_stored_context_survives_restart_and_more_than_four_turns(self):
        from travel_agent.orchestrator.context.manager import ContextManager
        from app.api.chat import public_conversation
        def worker(case, update):
            self.cases.append(case)
            task = dict(id='task_1',agent='planning',request=case['query'],depends_on=[],
                        status='completed',result=dict(session={'spec':{'core':{'days':2}}},
                        dependency_events=[dict(poi={'_id':'a','canonical_name':'A'},day=1,kind='sight')]))
            memory = ContextManager(case['memory']).finish([task])
            return dict(status='completed',tasks=[],answer='ok',_memory=memory)
        self.jobs.close()
        self.jobs = self.new_jobs(worker)
        parent = None
        for i in range(6):
            parent = self.submit(str(i),parent_id=parent)['id']
        saved = self.jobs.save_conversation('user:'+self.user,parent)
        self.assertNotIn('_memory',public_conversation(saved)['turns'][0])
        self.jobs.close()
        self.jobs = self.new_jobs(worker)
        self.submit('again',parent_id=parent,conversation_id=saved['id'])
        memory = self.cases[-1]['memory']
        self.assertEqual(memory['number'],7)
        self.assertEqual(memory['records']['t1_task_1']['session']['spec']['core']['days'],2)

    def test_save_full_thread_then_restore_context_and_itinerary(self):
        first = self.submit("Lên lịch tham quan một ngày.")
        second = self.submit("Thêm Dinh Độc Lập vào ngày 1.", parent_id=first["id"])
        saved = self.jobs.save_conversation("user:" + self.user, second["id"])
        thread = saved["id"]
        self.assertEqual([turn["id"] for turn in saved["turns"]], [first["id"], second["id"]])
        self.assertEqual(self.jobs.save_conversation("user:" + self.user, second["id"])["id"], thread)
        self.assertEqual(saved["title"], first["query"])

        self.jobs.close()
        self.store = ConversationStore(self.accounts)
        self.jobs = self.new_jobs()
        self.assertEqual(self.jobs.get("user:" + self.user, first["id"])["conversation_id"], thread)
        third = self.submit("Đổi điểm vừa nói.", parent_id=second["id"], conversation_id=thread)
        context = json.loads(self.cases[-1]["router_context"]["previous_turn"])
        self.assertEqual(context["days"][0]["visits"], ["Dinh Độc Lập"])
        self.assertEqual(context["user_turns"], [first["query"], second["query"]])
        updated = self.store.read(self.user, thread)
        self.assertEqual([turn["id"] for turn in updated["turns"]], [first["id"], second["id"], third["id"]])
        self.assertEqual(updated["turns"][-1]["status"], "completed")
        with self.assertRaises(AccountError) as caught:
            self.jobs.submit("user:" + self.user, "Lượt cũ", parent_id=second["id"], conversation_id=thread)
        self.assertEqual(caught.exception.status, 409)

    def test_limit_idempotent_save_owner_privacy_and_delete(self):
        owner = "user:" + self.user
        saved = []
        for index in range(LIMIT):
            job = self.submit(f"Cuộc chat {index + 1}")
            saved.append(self.jobs.save_conversation(owner, job["id"]))
        overflow = self.submit("Cuộc chat chưa lưu")
        with self.assertRaises(AccountError) as caught:
            self.jobs.save_conversation(owner, overflow["id"])
        self.assertEqual(caught.exception.status, 409)
        first = saved[0]
        first_job = first["turns"][0]["id"]
        self.assertEqual(self.jobs.save_conversation(owner, first_job)["id"], first["id"])
        self.assertEqual(self.store.list(self.other), [])
        for action in (self.store.read, self.store.delete):
            with self.assertRaises(AccountError) as caught:
                action(self.other, first["id"])
            self.assertEqual(caught.exception.status, 404)
        with self.assertRaises(KeyError):
            self.jobs.get("user:" + self.other, first_job)
        self.store.delete(self.user, first["id"])
        with self.assertRaises(KeyError):
            self.jobs.get(owner, first_job)
        self.jobs.save_conversation(owner, overflow["id"])
        self.assertEqual(len(self.store.list(self.user)), LIMIT)

    def test_restart_interrupts_pending_turn_and_keeps_last_good_context(self):
        owner = "user:" + self.user
        first = self.submit("Hỏi về Dinh Độc Lập.")
        thread = self.jobs.save_conversation(owner, first["id"])["id"]
        self.jobs.close()
        requested = {"id":"queued-turn", "query":"Thêm bữa trưa.", "status":"queued", "tasks":[], "answer":""}
        self.store.start_turn(self.user, thread, first["id"], requested)
        self.jobs = self.new_jobs()
        self.assertEqual(self.jobs.get(owner, requested["id"])["status"], "failed")
        self.submit("Gợi ý bữa trưa gần đó.", conversation_id=thread, parent_id=requested["id"])
        context = json.loads(self.cases[-1]["router_context"]["previous_turn"])
        self.assertIn("Dinh Độc Lập", context["answer"])
        self.assertIn(requested["query"], context["user_turns"])

    def test_deleted_active_thread_cannot_be_recreated_by_worker(self):
        entered, release = threading.Event(), threading.Event()
        def blocked(case, update):
            if case["query"] == "Đang trả lời":
                entered.set()
                release.wait(3)
            return self.runner(case, update)
        self.jobs = self.new_jobs(blocked)
        self.addCleanup(release.set)
        owner = "user:" + self.user
        first = self.submit("Hỏi về Dinh Độc Lập.")
        thread = self.jobs.save_conversation(owner, first["id"])["id"]
        pending = self.jobs.submit(owner, "Đang trả lời", conversation_id=thread, parent_id=first["id"])
        self.assertTrue(entered.wait(2))
        self.store.delete(self.user, thread)
        release.set()
        self.jobs.close()
        self.assertEqual(self.store.list(self.user), [])
        with self.assertRaises(KeyError):
            self.jobs.get(owner, pending["id"])


if __name__ == "__main__":
    unittest.main()
