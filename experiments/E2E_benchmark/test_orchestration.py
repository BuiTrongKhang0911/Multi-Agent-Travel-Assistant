"""Offline regression tests for graph scoring."""
import unittest

from verify_orchestration import orch

R, G, P = 'recommendation', 'tour_guide', 'planning'


def output(*agents):
    tasks = [dict(agent=a, id=f'task_{i}', status='completed', request=str(i),
                  result={'pois': [{'_id': 'A'}]}) for i, a in enumerate(agents, 1)]
    return dict(routing={}, task_results=tasks, orchestration_trace={})


def ref(agent):
    return dict(turn=1, agent=agent, position=1)


class OrchestrationTests(unittest.TestCase):
    def test_missing_target_and_micro(self):
        gold = [dict(agent=R), dict(agent=G, references=[ref(R)])]
        miss = orch.score(gold, [output(R)])
        self.assertEqual(miss['node']['f1'], 2/3)
        self.assertEqual(miss['edge']['f1'], 0)
        self.assertEqual(miss['handoff']['exact_match'], 0)
        single = orch.score([dict(agent=G)], [output(G)])
        self.assertIsNone(single['edge']['f1'])
        self.assertEqual(orch.aggregate([miss, single])['node']['f1'], 4/5)

    def test_missing_source_and_duplicate_delivery(self):
        gold = [dict(agent=R), dict(agent=G, references=[ref(R)])]
        row = output(R, G)
        row['orchestration_trace']['task_2'] = dict(selected_ids=['A', 'A'])
        self.assertEqual(orch.score(gold, [row])['handoff']['exact_match'], 0)
        row['task_results'][0]['result'] = {}
        self.assertEqual(orch.score(gold, [row])['handoff'], orch.hem(0, 0, 1))

    def test_edit_and_reference_are_different(self):
        second = output(R)
        entry = second['orchestration_trace']['task_1'] = dict(previous='t1_task_1')
        gold = [dict(agent=R, modify_turn=1)]
        self.assertEqual(orch.score(gold, [output(R), second])['edge']['f1'], 1)
        second['orchestration_trace']['task_1'] = dict(sources=[entry['previous']])
        self.assertEqual(orch.score(gold, [output(R), second])['edge']['f1'], 0)

    def test_split_guide_and_schedule_order(self):
        gold = [dict(agent=R), dict(agent=P),
                dict(agent=G, allow_split=2, references=[ref(R), dict(ref(P), day=2)])]
        row = output(R, P, G, G)
        row['task_results'][1]['result']['dependency_events'] = [
            dict(kind=k, day=d, start=s, poi={'_id': pid}) for k, d, s, pid in
            [('sight', 1, 500, 'C'), ('meal', 2, 520, 'D'),
             ('sight', 2, 620, 'E'), ('sight', 2, 560, 'B')]]
        trace = row['orchestration_trace']
        trace['task_3'] = dict(sources=['t1_task_1'], selected_ids=['A'])
        trace['task_4'] = dict(sources=['t1_task_2'], selected_ids=['B'])
        score = orch.score(gold, [row])
        self.assertEqual(score['node']['tp'], 3)
        self.assertEqual(score['edge']['tp'], 2)
        self.assertEqual(score['handoff']['exact_match'], 1)
        trace['task_3']['selected_ids'], trace['task_4']['selected_ids'] = ['B'], ['A']
        self.assertEqual(orch.score(gold, [row])['handoff']['exact_match'], 0)


if __name__ == '__main__':
    unittest.main()
