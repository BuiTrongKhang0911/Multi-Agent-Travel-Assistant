"""Offline regression tests for the Router's validation repair."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock

from .orchestrator import ModelRoutingOutput, RoutingInput, route


class RouterRepairTests(unittest.TestCase):
    def test_repairs_invalid_json_then_keeps_the_valid_result(self):
        attempts = []

        async def caller(_instructions, payload):
            attempts.append(json.loads(payload))
            if len(attempts) == 1:
                return ModelRoutingOutput.model_validate_json('{"status":')
            return ModelRoutingOutput.model_validate({
                'status': 'route', 'tasks': [{'agent': 'tour_guide', 'request': 'Địa chỉ của chợ ở đâu?'}],
            })

        errors = []
        result = asyncio.run(route(RoutingInput(query='Địa chỉ của chợ ở đâu?'), caller,
                                   on_validation_error=errors.append))
        self.assertEqual(attempts[1]['query'], attempts[0]['query'])
        self.assertEqual(attempts[1]['routing_validation_feedback'], json.loads(json.dumps(errors[0])))
        self.assertEqual(errors[0][0]['type'], 'json_invalid')
        self.assertNotIn('input', errors[0][0])
        self.assertEqual(result.tasks[0].agent, 'tour_guide')

    def test_repairs_bad_source_by_requesting_clarification(self):
        responses = [
            {'status': 'route', 'tasks': [{'agent': 'planning', 'request': 'Lập lịch đi các điểm vừa gợi ý.',
                                          'recommendation_sources': [1], 'exact_sights': True}]},
            {'status': 'clarification_required', 'tasks': [], 'message': 'Bạn muốn ghé những địa điểm nào?'},
        ]
        caller = AsyncMock(side_effect=responses)
        result = asyncio.run(route(RoutingInput(query='Lập lịch đi các điểm vừa gợi ý.'), caller))
        self.assertEqual(result.status, 'clarification_required')
        self.assertEqual(result.tasks, [])
        feedback = json.loads(caller.await_args.args[1])['routing_validation_feedback']
        self.assertIn('distinct Recommendation task positions', feedback[0]['msg'])
