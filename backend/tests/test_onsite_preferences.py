from travel_agent.planning.config import allows_onsite


def test_generic_food_budget():
    assert allows_onsite([], 1, 'lunch')
    assert allows_onsite([dict(template='price_cap', params=dict(target='meal', unit='person'))], 1, 'lunch')


def test_meal_preferences():
    for template in ('count', 'prefer', 'avoid', 'only'):
        for key in ('dishes', 'names', 'tags', 'new_tags'):
            r = dict(template=template, params=dict(target='meal', filter={key: ['x']},
                                                   scope=dict(days=[2], meals=['lunch'])))
            assert not allows_onsite([r], 2, 'lunch')
            assert allows_onsite([r], 2, 'dinner')
            assert allows_onsite([r], 1, 'lunch')


def test_visit_and_custom():
    r = dict(template='visit', params=dict(target='meal', name='Quán A', day=1, meal='lunch'))
    assert not allows_onsite([r], 1, 'lunch')
    assert allows_onsite([r], 1, 'breakfast')
    assert allows_onsite([dict(template='prefer', params=dict(target='sight', filter={'tags': ['cho']}))], 1, 'lunch')
    assert not allows_onsite([dict(template='custom', params=dict(expr="count(meals, label(x, 'phở')) > 0"))], 1, 'lunch')


def test_short_market_in_solver():
    from types import SimpleNamespace as Obj
    from travel_agent.planning.solver import TripModel
    day = Obj(start=600, end=900, weekday='monday', index=1, meals=['lunch'])
    sight = Obj(id='market', category='traditional_market', intervals=lambda w: [(600,900)],
                duration=(20,40), quality=1, onsite_meals=['lunch'], onsite_cost=30000)
    ticket = Obj(min_minutes=20, max_minutes=40, total_vnd=0, violates=[])
    for preference, eat, duration, feasible in [(False, True, 80, True), (False, False, 80, False),
                                                 (True, False, 40, True), (True, True, 80, False)]:
        reqs = [dict(id='r', template='avoid', params=dict(target='meal', filter={'dishes':['cơm']}))] if preference else []
        g = Obj(days=[day], travelers=1, requirements=reqs)
        model = TripModel(None, g, Obj(hotels=[]))
        node = model._sight_node(day, sight, [ticket])
        model.m.Add(node.dur == duration)
        model.m.Add(node.onsite.get('lunch', 0) == int(eat))
        result = model.cp.CpSolver().Solve(model.m)
        assert (result in (model.cp.OPTIMAL, model.cp.FEASIBLE)) == feasible
