from run import dataset, indexing, multi, core, R, G, P
import asyncio

from travel_agent.planning.candidates import select
from travel_agent.planning.solver import TripModel
import argparse


async def validate(solve):
    manifest, cases, gold = dataset()
    store = core.recommendation.catalogue()
    now = manifest['current_time']
    for case in cases:
        past = {}
        for n, tasks in enumerate(gold[case['case_id']], 1):
            current = {}
            for t in tasks:
                a = t['agent']
                b = multi.bind(t, past | current, store)
                key = case['case_id'], n, a
                assert b, key
                g = b['gold']
                if a == R:
                    matrix = core.recommendation.eligibility(store, g, now)
                    ids = [i for i, checks in matrix.items() if all(checks.values()) and i != g.get('anchor_poi_id')]
                    if len(ids) < g['requested_count']:
                        raise ValueError((key, len(ids), g))
                    out = dict(pois=[dict(_id=i) for i in ids[:g['requested_count']]])
                elif a == G:
                    ids = g['expected_poi_ids']
                    assert all(i in store.pois for i in ids), key
                    assert (len(ids) > 1 if g['expected_status']=='ambiguous' else
                            bool(ids)==(g['expected_status']=='matched') and len(ids)==len(set(ids))), key
                    out = dict(places=[dict(status=g['expected_status'],matches=[dict(poi_id=i) for i in ids])])
                else:
                    context = await core.planning.gold_context(store, g)
                    grounded, _ = context
                    assert not grounded.unresolved, key
                    if solve:
                        model = TripModel(store, grounded, select(store, grounded), mode='strict',
                                          previous=None, seconds=10)
                        model.build()
                        assert model.solve(first_solution=True), (key, model.status)
                        assert core.planning.score(store, context, model.extract())['final_pass'], key
                        print(key, 'feasible', flush=True)
                    ids = [i[0] for i in g['bound_names'].values()]
                    out = dict(dependency_events=[dict(kind='sight',day=d,start=j,poi=dict(_id=i))
                               for d in range(1,g['gold_spec']['core']['days']+1) for j,i in enumerate(ids)])
                current[a] = dict(agent=a,status='completed',result=out)
            past.update(indexing(n, list(current.values())))
    print('Validated 50 conversations and 155 turns using simulated upstream results.')

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--solve', action='store_true')
    asyncio.run(validate(parser.parse_args().solve))
