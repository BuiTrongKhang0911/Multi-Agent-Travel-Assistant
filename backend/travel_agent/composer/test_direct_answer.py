"""Regression checks for direct composition and closed selected-POI input."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock

from travel_agent.composer.response_composer import compose, compose_answers, evidence_bundle
from travel_agent.orchestrator.orchestrator import RoutingInput
from travel_agent.orchestrator.pipeline import run


def recommendation():
    candidates=[{'poi':dict(fsq_place_id=identity,canonical_name=identity,
        latitude=10,longitude=106,web=['https://example.invalid'],
        facilities=['feature'],rating=[dict(source='source',score=4,scale=5,
        review_count=7,source_url='https://example.invalid')])}
        for identity in ['a','b','c']]
    return dict(candidates=candidates,search_plan={'requested_count':2},
        selection=dict(selected_ids=['b','a'],assessments=[dict(fsq_place_id=identity,
            decision='eligible',reason='Documented experience',limitations=[])
            for identity in ['a','b','c']],limitations=[]),
        pois=[candidates[1]['poi'],candidates[0]['poi']],geography={'status':'resolved'})


class DirectAnswerTests(unittest.TestCase):
    def setUp(self):
        self.rec = dict(id='task_1', agent='recommendation', request='Suggest a museum and a park',
                        status='completed', result={'answer': '## Museum\nWar-era artifacts.\n\n## Park',
                                                    'pois': [{'fsq_place_id': 'museum'}, {'fsq_place_id': 'park'}]})
        self.guide = dict(id='task_2', agent='tour_guide', request='Explain what the museum displays',
                          status='completed', depends_on=['task_1'], result={
                              'answer': '## Museum\nThe exhibits include war-era artifacts.',
                              'places': [{'status': 'matched', 'matches': [{'poi_id': 'museum'}]}]})
        self.plan = dict(id='task_3', agent='planning', request='Plan the visit', status='completed',
                         depends_on=['task_1'], result={
                             'answer': '### Ngày 1\n- 09:18 Bảo tàng\n\n**Chi phí ước tính:** 780.000đ',
                             'planning_status': 'complete'})

    def test_keeps_exact_answers_and_inserts_framing_after_omission(self):
        layout = {'intro': 'Here are the suggested stops.',
                  'transitions': [{'before_task_id': 'task_3', 'text': 'Here is the itinerary.'}],
                  'answer_task_ids': ['task_1', 'task_3']}
        caller = AsyncMock(return_value=layout)
        tasks = [self.rec, self.guide, self.plan]
        answer, evidence = asyncio.run(compose_answers('Suggest, explain and plan a visit', tasks, caller))
        caller.assert_awaited_once()
        payload = json.loads(caller.await_args.args[1])
        self.assertEqual([task['answer'] for task in payload['tasks']],
                         [task['result']['answer'] for task in tasks])
        self.assertEqual(payload['omission_candidates'], {'task_2': ['task_1']})
        self.assertEqual(answer.answer, '\n\n'.join([layout['intro'], self.rec['result']['answer'],
                                                     'Here is the itinerary.', self.plan['result']['answer']]))
        self.assertEqual(evidence['semantic_output'], layout)
        self.assertEqual(evidence['displayed_task_ids'], ['task_1', 'task_3'])

    def test_can_keep_guide_with_distinct_detail_about_same_place(self):
        self.guide['request'] = 'When was the museum founded?'
        self.guide['result']['answer'] = 'The museum was founded in 1975.'
        caller = AsyncMock(return_value={'intro': '', 'transitions': [], 'answer_task_ids': ['task_1', 'task_2']})
        answer, evidence = asyncio.run(compose_answers('Suggest a museum and explain its history',
                                                       [self.rec, self.guide], caller))
        self.assertEqual(answer.answer, self.rec['result']['answer'] + '\n\n' + self.guide['result']['answer'])
        self.assertEqual(evidence['omission_candidates'], {'task_2': ['task_1']})
        self.assertEqual(evidence['semantic_output']['answer_task_ids'], ['task_1', 'task_2'])

    def test_rejects_omissions_outside_the_eligible_guide_tasks(self):
        unmatched = {'status': 'ambiguous', 'matches': [{'poi_id': 'museum'}, {'poi_id': 'other'}]}
        uncovered = {'status': 'matched', 'matches': [{'poi_id': 'other'}]}
        ambiguous_guide = {**self.guide, 'result': {**self.guide['result'],
                                                   'places': [*self.guide['result']['places'], unmatched]}}
        uncovered_guide = {**self.guide, 'result': {**self.guide['result'],
                                                   'places': [*self.guide['result']['places'], uncovered]}}
        for tasks, omitted in (
            ([self.rec, self.guide], 'task_1'),
            ([self.rec, self.plan], 'task_3'),
            ([self.guide, self.plan], 'task_2'),
            ([self.rec, ambiguous_guide], 'task_2'),
            ([self.rec, uncovered_guide], 'task_2'),
        ):
            with self.subTest(tasks=tasks, omitted=omitted):
                retained = [task['id'] for task in tasks if task['id'] != omitted]
                caller = AsyncMock(return_value={'intro': '', 'transitions': [], 'answer_task_ids': retained})
                answer, evidence = asyncio.run(compose_answers('Question', tasks, caller))
                self.assertEqual(answer.answer, '\n\n'.join(task['result']['answer'] for task in tasks))
                self.assertEqual(evidence['fallback_error_type'], 'ValueError')

    def test_falls_back_to_verbatim_answers_for_model_errors_and_bad_layouts(self):
        skipped = dict(id='task_4', agent='planning', request='Plan the following day',
                       status='skipped_dependency', result={'answer': 'Which day did you mean?'})
        failed = dict(id='task_5', agent='planning', request='Plan a day trip', status='failed', result=None)
        tasks = [self.rec, self.guide, skipped, failed]
        invalid_outputs = [
            {'sections': [{'task_id': 'task_1', 'answer': 'A rewritten answer'}]},
            {'intro': 'Intro', 'transitions': [{'before_task_id': 'task_2', 'text': 'Transition'}],
             'answer_task_ids': ['task_1']},
            {'intro': '', 'transitions': []},
        ]
        callers = [AsyncMock(side_effect=RuntimeError)]
        callers.extend(AsyncMock(return_value=raw) for raw in invalid_outputs)
        for caller in callers:
            answer, evidence = asyncio.run(compose_answers('Question', tasks, caller, 'Routing notice.'))
            self.assertEqual(answer.answer, '\n\n'.join([self.rec['result']['answer'], self.guide['result']['answer'],
                                                         skipped['result']['answer'],
                                                         'Could not complete this request — Plan a day trip',
                                                         'Routing notice.']))
            self.assertIn('fallback_error_type', evidence)

    def test_single_guide_goes_directly_to_answer(self):
        caller = AsyncMock()
        answer, _ = asyncio.run(compose_answers('Explain the museum', [self.guide], caller))
        caller.assert_not_awaited()
        self.assertEqual(answer.answer, self.guide['result']['answer'])

    def test_mixed_answer_preserves_tour_guide_clarification(self):
        rec = dict(id='task_1',agent='recommendation',request='Suggest a place',
                   status='completed',result=recommendation())
        guide = dict(id='task_2',agent='tour_guide',request='Explain Place',
                     status='completed',result={'pois': [], 'answer': 'Which branch?\n\n- 12 Example Street'})

        async def caller(prompt,payload):
            self.assertEqual([task['task_id'] for task in json.loads(payload)['tasks']], ['task_1'])
            return {'sections': [{'task_id': 'task_1',
                                  'items': [{'poi_id': 'b', 'description': 'Suggested visit.'}], 'note': ''}]}

        output,bundle=asyncio.run(compose('Question',[rec,guide],caller))
        self.assertIn('Suggested visit.',output.answer)
        self.assertIn(guide['result']['answer'],output.answer)
        self.assertEqual(bundle['tasks'][1]['selected_ids'],[])

    def test_composer_sees_only_selected_records_in_selection_order(self):
        task=dict(id='task_1',agent='recommendation',request='Request',status='completed',
                  result=recommendation())
        bundle=evidence_bundle('Question',[task])
        records=bundle['tasks'][0]['pois']
        self.assertEqual([p['_id'] for p in records],['b','a'])
        self.assertNotIn('latitude',records[0])
        self.assertNotIn('web',records[0])
        self.assertNotIn('source_url',records[0]['rating'][0])

    def test_semantic_sections_are_rendered_from_original_poi(self):
        task=dict(id='task_1',agent='recommendation',request='Request',status='completed',
                  result=recommendation())
        unavailable=dict(id='task_2',agent='tour_guide',request='Other need',
                         status='unavailable',result=None)
        async def caller(prompt,payload):
            self.assertEqual(len(json.loads(payload)['tasks']),2)
            return {'sections':[
                {'task_id':'task_1','items':[{'poi_id':'b','description':'Documented experience.'}], 'note':''},
                {'task_id':'task_2','items':[], 'note':'Not available.'}]}
        output,_=asyncio.run(compose('Question',[task,unavailable],caller))
        self.assertIn('### 1. b',output.answer)
        self.assertIn('Documented experience.',output.answer)
        self.assertIn('source: 4/5 (7 reviews)',output.answer)
        self.assertIn('Not available.',output.answer)
        self.assertNotIn('### 2.',output.answer)
        self.assertEqual(set(output.model_dump()),{'answer'})

    def test_empty_selection_does_not_call_model(self):
        payload=recommendation();payload['selection']['selected_ids']=[]
        task=dict(id='task_1',agent='recommendation',request='Request',status='completed',result=payload)
        async def caller(*args):
            raise AssertionError('No evidence should not trigger a model call')
        answer,_=asyncio.run(compose('Question',[task],caller))
        self.assertIn('No sufficiently supported',answer.answer)

    def test_end_to_end_executor_returns_exact_composer_answer(self):
        async def router(*args):
            return dict(status='route',tasks=[dict(agent='recommendation',request='Request')],
                        message='Action is unavailable.')
        async def handler(*args):return recommendation()
        async def caller(prompt,payload):
            self.assertEqual(json.loads(payload)['routing_message'],'Action is unavailable.')
            return {'sections':[{'task_id':'task_1','items':[{'poi_id':'b','description':'Supported description.'}], 'note':''}]}
        result=asyncio.run(run(RoutingInput(query='Question'),router,
            {'recommendation':handler},caller))
        self.assertIn('Supported description.',result['answer'])
        self.assertIn('Action is unavailable.',result['answer'])
        self.assertEqual(result['composer_output'],{'answer':result['answer']})

    def test_unknown_id_is_rejected(self):
        task=dict(id='task_1',agent='recommendation',request='Request',status='completed',result=recommendation())
        async def caller(*args):
            return {'sections':[{'task_id':'task_1','items':[{'poi_id':'unselected','description':'Unsupported.'}],'note':''}]}
        with self.assertRaises(ValueError):asyncio.run(compose('Question',[task],caller))

    def test_fact_values_official_site_and_three_reference_limit(self):
        from travel_agent.composer.presentation import render_answer
        from travel_agent.composer.response_composer import Composition
        data=recommendation();poi=data['pois'][0]
        poi.update(address='12 Example Street',phone='0123456789',official_website='https://official.example',
            costs=[{'amount':65000,'type':'food_drink','currency_code':'VND','description':'Specific dish, weekday only'}],
            opening_hours={'weekly_periods':[{'day_of_week':'friday','opens_at':'22:00','closes_at':'01:00'}]},
            web=['https://reference.example/1','https://reference.example/2','https://www.google.com/maps?cid=123'])
        task=dict(id='task_1',result=data)
        composition=Composition(sections=[{'task_id':'task_1','items':[{'poi_id':'b','description':'A documented experience.'}],'note':''}])
        answer=render_answer('Question',[task],composition)
        self.assertIn('12 Example Street',answer)
        self.assertIn('65,000 VND',answer)
        self.assertIn('weekday only',answer)
        self.assertIn('22:00–01:00 (next day)',answer)
        self.assertIn('0123456789',answer)
        self.assertIn('[Website](https://official.example)',answer)
        refs=answer.split('## References')[1].strip().splitlines()
        self.assertEqual(len(refs),3)
        self.assertIn('Google Maps',refs[0])


if __name__=='__main__':unittest.main()
