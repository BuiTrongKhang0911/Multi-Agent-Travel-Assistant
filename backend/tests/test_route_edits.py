import copy
import json
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.route_edits import router
from pathlib import Path
from travel_agent.planning.kb.store import Store
from tests.poi_fixture import fixture_records

DEMO = Path(__file__).parent / "fixtures/itinerary.json"


class RouteEditTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("app.services.route_edits.get_live_store", return_value=Store(fixture_records())))
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)
        self.plan = json.loads(DEMO.read_text(encoding="utf-8"))
        self.original = copy.deepcopy(self.plan)
        self.day = self.plan["days"][0]
        self.stop = self.day["events"][-1]
        self.target = {"plan": self.plan, "day": self.day["day"], "_id": self.stop["_id"]}

    def options(self, query=""):
        result = self.client.post("/routes/replacements/options", json={**self.target, "query": query})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["options"]

    def preview(self, identity):
        result = self.client.post("/routes/replacements/preview", json={**self.target, "replacement_id": identity})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_suggestions_preserve_existing_stops_and_update_schedule(self):
        options = self.options()
        self.assertTrue(options)
        suggested = options[0]["_id"]
        result = self.preview(suggested)
        self.assertTrue(result["can_apply"], result)
        revised = result["plan"]
        events = revised["days"][0]["events"]
        self.assertEqual([e["_id"] for e in events[:-1]], [e["_id"] for e in self.day["events"][:-1]])
        self.assertEqual(events[-1]["_id"], suggested)
        self.assertEqual(revised["days"][1], self.plan["days"][1])
        self.assertEqual(revised["hotel"], self.plan["hotel"])
        self.assertTrue(revised["check"]["all_hard_ok"])
        self.assertEqual(revised["costs"]["total"], result["new_cost"])
        self.assertNotEqual(result["old"]["minutes"], result["new"]["minutes"])
        self.assertEqual(self.plan, self.original)

    def test_punctuation_does_not_trigger_automatic_suggestions(self):
        self.assertEqual(self.options(" ...?! "), [])
        self.assertEqual(self.options("Bưu điện Trung tâm Sài Gòn"),
                         self.options("buu dien trung tam sai gon"))

    def test_search_returns_closed_option_with_explanation_on_preview(self):
        option = self.options("buu dien trung tam sai gon")[0]
        result = self.preview(option["_id"])
        self.assertFalse(result["can_apply"])
        self.assertIn("giờ mở cửa", result["issues"][0])
        self.assertNotIn("plan", result)
        self.assertFalse(self.preview(self.day["events"][0]["_id"])["can_apply"])

    def test_a_new_budget_violation_prevents_apply(self):
        option = self.options()[0]
        self.plan["revision_context"]["spec"]["requirements"].append({
            "id": "test_budget", "kind": "hard", "template": "budget",
            "params": {"category": "total", "amount": 1}, "source_text": "Ngân sách tối đa",
        })
        result = self.preview(option["_id"])
        self.assertFalse(result["can_apply"])
        self.assertIn("Ngân sách tối đa", result["issues"][0])

    def test_legacy_lacks_constraints_and_party_size_instead_of_claiming_verification(self):
        option = self.options()[0]
        self.plan.pop("revision_context")
        self.plan.pop("travelers")
        result = self.preview(option["_id"])
        self.assertTrue(result["can_apply"], result)
        self.assertIsNone(result["new_cost"])
        self.assertIsNone(result["plan"]["check"])
        self.assertTrue(result["warnings"])


if __name__ == "__main__":
    unittest.main()
