import json
import unittest

from travel_agent.orchestrator.context.manager import ContextManager, FollowRoute
from travel_agent.orchestrator.context.state import history
from travel_agent.orchestrator.orchestrator import RoutingInput
from travel_agent.orchestrator.dependencies import collect_references
from travel_agent.recommendation.planner.label_planner import LabelSearchPlan, merge_searches

POI = dict(_id='id_a',canonical_name='A')
OTHER = dict(_id='id_b',canonical_name='B')


class Repo:
    def by_ids(self, ids):
        return [dict(poi=p) for p in [POI,OTHER] if p['_id'] in ids]


def task(i, agent, result=None, deps=()):
    return dict(id=f'task_{i}',agent=agent,request=f'question {i}',depends_on=list(deps),
                status='completed' if result else 'skipped_dependency',result=result)


def saved(*tasks):
    memory = ContextManager(history([])).finish(tasks)
    return history([dict(query='initial',_memory=json.loads(json.dumps(memory)))])


class ContextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.amb = dict(places=[dict(status='ambiguous',query='unknown',matches=[POI,OTHER])])
        self.plan = dict(session=dict(spec={'core':{'days':1}}), planning_status='complete',
            dependency_events=[dict(poi=POI,kind='sight',day=1,start=540,end=600,weekday='sunday')])

    def test_resume_chain_only(self):
        cm = ContextManager(saved(task(1,'tour_guide',self.amb),task(2,'recommendation',deps=['task_1']),
                                  task(3,'planning',deps=['task_2']),task(4,'planning',self.plan)))
        decision = cm.selection('id_b','t1_task_1_c1')
        result = cm.compile(decision)
        self.assertEqual([t.depends_on for t in result.tasks],[[],['task_1'],['task_2']])
        self.assertEqual(cm.actions['task_1']['choice']['_id'],'id_b')
        with self.assertRaises(ValueError):
            cm.selection('foreign')

    def test_join_resumes_with_old_sibling(self):
        cm = ContextManager(saved(task(1,'tour_guide',self.amb),task(2,'planning',self.plan),
                                  task(3,'recommendation',deps=['task_1','task_2'])))
        resumed = cm.compile(cm.selection('id_b')).tasks[1]
        self.assertEqual(resumed.depends_on,['task_1'])
        self.assertEqual(cm.sources(resumed,Repo())[0]['id'],'t1_task_2')

    def test_multiple_questions_and_cancel(self):
        cm = ContextManager(saved(task(1,'tour_guide',self.amb),task(2,'tour_guide',self.amb)))
        with self.assertRaises(ValueError):
            cm.selection('id_a')
        decision = cm.selection('id_a','t1_task_2_c1')
        decision.cancel_clarifications = ['t1_task_1_c1']
        cm.compile(decision)
        self.assertEqual(cm.closed,['t1_task_1_c1'])
        self.assertEqual(cm.actions['task_1']['old']['id'],'t1_task_2')

    def test_history_hand_off_preserves_time_and_id(self):
        cm = ContextManager(saved(task(1,'planning',self.plan)))
        result = cm.compile(FollowRoute(tasks=[dict(agent='tour_guide', request='first sight',
                                                history_sources=['t1_task_1'])]))
        t = result.tasks[0]
        refs = collect_references(t.model_copy(update={'depends_on':['t1_task_1']}),cm.sources(t,Repo()))
        self.assertEqual(refs['ref_1']['poi']['_id'],'id_a')
        self.assertEqual(refs['ref_1']['start'],540)
        self.assertNotIn('spec',json.dumps(cm.context()))

    async def test_unknown_source_fails_closed(self):
        cm = ContextManager(saved(task(1,'planning',self.plan)))
        async def caller(*_):
            return dict(tasks=[dict(agent='planning',request='edit',modify_task='foreign')])
        result = await cm.route(RoutingInput(query='edit'),caller)
        self.assertEqual(result.status,'clarification_required')

    def test_add_old_suggestion_to_plan(self):
        cm = ContextManager(saved(task(1,'planning',self.plan),task(2,'recommendation',dict(pois=[POI,OTHER],
            search_results=[dict(pois=[POI,OTHER],target='sight',requested_count=2,count_explicit=True)]))))
        t = cm.compile(FollowRoute(tasks=[dict(agent='planning',request='add second',
            modify_task='t1_task_1',history_sources=['t1_task_2'])])).tasks[0]
        self.assertEqual(cm.actions[t.id]['old']['session'], self.plan['session'])
        self.assertEqual(cm.sources(t,Repo())[0]['result']['pois'][1],OTHER)

    def test_revision_preserves_price_count_and_negatives(self):
        old = LabelSearchPlan(searches=[dict(target='meal',filter=dict(exclude_tags=['a']),
            requested_count=2,count_explicit=True,cost=dict(max_amount=60000),
            location=dict(mode='near_place',anchor_ref='ref_1',radius_m=1000))])
        new = LabelSearchPlan(searches=[dict(target='meal',filter={},
            location=dict(mode='near_place',anchor_ref='ref_2',radius_m=2000))])
        search = merge_searches(old.model_dump(),new,['radius_m']).searches[0]
        self.assertEqual((search.requested_count,search.count_explicit,search.cost.max_amount),(2,True,60000))
        self.assertEqual((search.location.radius_m,search.anchor_ref),(2000,'ref_1'))
        self.assertEqual(search.filter.exclude_tags,['a'])

    async def test_one_edit_uses_current_message_even_if_router_copied_old_request(self):
        cm = ContextManager(saved(task(1,'planning',self.plan),task(2,'recommendation',dict(pois=[POI],
            search_results=[dict(target='meal',pois=[POI],count_explicit=False,requested_count=5)]))))
        async def caller(*_):
            return dict(tasks=[dict(agent='recommendation',request='find places within 1 km',
                modify_task='t1_task_2',history_sources=['t1_task_1'],change_fields=['radius_m'])])
        result = await cm.route(RoutingInput(query='increase to 2 km'),caller)
        self.assertEqual(result.tasks[0].request,'increase to 2 km')
        self.assertEqual(cm.actions['task_1']['history'],[])

    def test_radius_edit_does_not_use_previous_results_as_anchors(self):
        cm = ContextManager(saved(task(1,'recommendation',dict(pois=[POI],search_results=[
            dict(target='meal',pois=[POI],count_explicit=False,requested_count=5)]))))
        cm.compile(FollowRoute(tasks=[dict(agent='recommendation',request='2 km',
            modify_task='t1_task_1',history_sources=['t1_task_1'],change_fields=['radius_m'])]))
        self.assertEqual(cm.actions['task_1']['history'],[])

    async def test_planning_reuses_unchanged_name_and_accepts_one_choice(self):
        from unittest.mock import patch, AsyncMock
        from travel_agent.planning.pipeline import resolve_named_places
        from travel_agent.shared.poi_resolver.schema import PlaceTarget
        from travel_agent.shared.poi_resolver.batch import Identity
        targets = {key:PlaceTarget(name=key) for key in ('Museum','Hotel')}
        spec = dict(requirements=[dict(kind='hard',params={'name':key}) for key in targets])
        session = {}
        responses = {targets['Museum']:(Identity(poi_ids=['id_a'],reason='unique'),[POI]),
                     targets['Hotel']:(Identity(poi_ids=['id_a','id_b'],reason='multiple'),[POI,OTHER])}
        with patch('travel_agent.planning.pipeline.resolve_many',new=AsyncMock(return_value=responses)):
            await resolve_named_places(Repo(),spec,{},None,'',None,session)
        self.assertEqual(session['bindings'],{'Museum':'id_a'})
        self.assertEqual(session['unresolved'][0]['key'],'Hotel')
        session['bindings']['Hotel']='id_b'
        bound,_,questions,_ = await resolve_named_places(Repo(),spec,{},None,'',None,session)
        self.assertFalse(questions)
        self.assertEqual(bound,{'Museum':['id_a'],'Hotel':['id_b']})

    def test_insufficient_results_acceptance_resumes_dependents(self):
        cm = ContextManager(saved(task(1,'recommendation',dict(pois=[POI],search_results=[
            dict(target='meal',pois=[POI],count_explicit=True,requested_count=3)])),
            task(2,'tour_guide',deps=['task_1'])))
        decision = FollowRoute(tasks=[dict(agent='recommendation',request='one is fine',
            clarification_id='t1_task_1_c1',accept_partial=True)])
        self.assertEqual(cm.compile(decision).tasks[1].depends_on,['task_1'])
        self.assertTrue(cm.actions['task_1']['accept'])

    def test_accept_preserves_anchor_in_next_snapshot(self):
        from travel_agent.orchestrator.context.state import restore_source,snapshot
        group=dict(pois=[POI],target='meal',count_explicit=True,requested_count=3,
                   geography={'anchor_poi_id':'id_b'})
        old=saved(task(1,'recommendation',dict(pois=[POI],search_results=[group])))['records']['t1_task_1']
        result=restore_source(old,Repo())['result']
        result['search_results'][0]['requested_count']=1
        row=snapshot(task(1,'recommendation',result),'t2_task_1',[],{},old['id'])
        self.assertEqual(row['groups'][0]['anchor'],'id_b')
        self.assertEqual(row['status'],'completed')

    def test_accept_and_revise_are_exclusive(self):
        cm=ContextManager(saved(task(1,'recommendation',dict(pois=[POI],search_results=[
            dict(pois=[POI],target='meal',requested_count=4,count_explicit=True)]))))
        decision=FollowRoute(tasks=[dict(agent='recommendation',request='extend the radius',
            clarification_id='t1_task_1_c1',change_fields=['radius_m'],accept_partial=True)])
        with self.assertRaises(ValueError):
            cm.compile(decision)
        decision.tasks[0].accept_partial=False
        cm.compile(decision)
        self.assertFalse(cm.actions['task_1']['accept'])

    async def test_postpone_does_not_close_pending_choice(self):
        cm=ContextManager(saved(task(1,'tour_guide',self.amb)))
        async def caller(_,payload):
            data=json.loads(payload)
            return dict(tasks=[dict(agent='tour_guide',request='describe the museum')],
                cancel_clarifications=[] if 'feedback' in data else ['t1_task_1_c1'])
        await cm.route(RoutingInput(query='I will decide later. Describe the museum.'),caller)
        self.assertFalse(cm.closed)
        self.assertIsNotNone(cm.selection('id_a'))

    def test_explicit_cancel_and_reference_evidence(self):
        query='Drop that search and add the second museum to the plan'
        route=FollowRoute(tasks=[dict(agent='planning',request=query,modify_task='t1_task_2',
            history_sources=['t1_task_1'])],cancel_clarifications=['x'],cancel_quote='Drop that search')
        with self.assertRaises(ValueError):
            ContextManager.validate_intent(route,query)
        route.tasks[0].new_reference_quote='the second museum'
        ContextManager.validate_intent(route,query)
        route.cancel_quote='invented'
        with self.assertRaises(ValueError):
            ContextManager.validate_intent(route,query)

    def test_removal_covers_only_real_removed_constraint(self):
        from travel_agent.planning.spec.model import anti_drop
        text='Bỏ điều kiện ghé bưu điện sau 22 giờ'
        prev={'requirements':[dict(id='r1')]}
        spec={'removed':[dict(id='r1',because=text)]}
        self.assertFalse(anti_drop(spec,text,previous=prev))
        self.assertTrue(anti_drop(spec,text+', bắt buộc ghé nhà hát',previous=prev))
        self.assertTrue(anti_drop(spec,text))
        spec['removed'][0]['id']='wrong'
        self.assertTrue(anti_drop(spec,text,previous=prev))

    def test_acceptance_is_owned_by_blocked_search_parent(self):
        group=dict(target='meal',pois=[POI],count_explicit=True,requested_count=3)
        cm=ContextManager(saved(task(1,'recommendation',dict(pois=[POI],search_results=[group])),
                                task(2,'tour_guide',deps=['task_1'])))
        decision=FollowRoute(tasks=[dict(agent='tour_guide',request='use those and continue',
            accept_partial=True,history_sources=['t1_task_1'])])
        output=cm.compile(decision)
        self.assertEqual([t.agent for t in output.tasks],['recommendation','tour_guide'])
        self.assertEqual(output.tasks[1].depends_on,['task_1'])
        self.assertEqual(cm.actions['task_1']['history'],[])

    def test_radius_replacement_is_not_an_increment(self):
        from travel_agent.recommendation.planner.label_planner import explicit_radius_edit
        self.assertEqual(explicit_radius_edit('Vẫn lấy ba, nới ra 1,5 km.'),1500)
        self.assertEqual(explicit_radius_edit('Thu hẹp còn 400 m'),400)
        self.assertIsNone(explicit_radius_edit('Tăng thêm 3 km'))
        self.assertIsNone(explicit_radius_edit('Từ 1 km nới ra 3 km'))

    def test_unspecified_count_is_not_pending(self):
        cm = ContextManager(saved(task(1,'recommendation',dict(pois=[POI],search_results=[
            dict(target='meal',pois=[POI],count_explicit=False,requested_count=5)]))))
        self.assertFalse(cm.pending)


class MealRadiusTests(unittest.TestCase):
    def test_far_onsite_lunch_does_not_block_visit_or_dinner(self):
        from types import SimpleNamespace as NS
        from unittest.mock import patch
        from travel_agent.planning.solver import Node, TripModel
        requirement = dict(id='r1',kind='hard',template='near',
                           params=dict(target='meal',place='anchor',km=2,scope={'meals':['lunch']}))
        store = NS(pois={'anchor': NS(lat=10.77,lon=106.7)})
        g = NS(resolved={'anchor':['anchor']}, days=[1],requirements=[requirement])
        model = TripModel(store,g,NS(hotels=[]))
        m = model.m
        visit, lunch, dinner = [m.NewBoolVar(key) for key in ('visit','lunch','dinner')]
        model.days[1]=[Node('sight',poi=NS(lat=10.77,lon=106.60),present=visit,
                            onsite={'lunch':lunch,'dinner':dinner})]
        with patch('travel_agent.planning.solver.labels.matches_onsite',return_value=True):
            model._requirement(requirement)
        m.Add(visit==1)
        m.Add(dinner==1)
        solver = model.cp.CpSolver()
        self.assertEqual(solver.Solve(m),model.cp.OPTIMAL)
        self.assertEqual(solver.Value(lunch),0)
