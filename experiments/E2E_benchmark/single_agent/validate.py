"""Validate single-agent cases against the frozen catalogue, without model calls."""
import argparse
import asyncio
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'experiments'))
from benchmark_runtime import bind_snapshot, input_path
bind_snapshot(Path(__file__).resolve().parents[1] / ".env")
from metrics import planning, recommendation, tour_guide
from travel_agent.planning.candidates import select
from travel_agent.planning.kb.store import Store
from travel_agent.planning.solver import TripModel

DATASET = Path(__file__).parent


def read(name):
    return list(map(json.loads, (DATASET / name).read_bytes().splitlines()))


def check_level(case, gold):
    key, agent = case['case_id'], case['agent']
    levels = ('easy', 'medium', 'hard')
    if agent == 'tour_guide':
        lookup = levels.index(case['lookup_difficulty'])
        topics = gold['answer_requirements']
        answer = max(2 if t == 'description' else
                     1 if t.split('.')[0] in ('opening_hours', 'costs', 'visit_duration')
                     else 0 for t in topics)
        assert case['answer_difficulty'] == (levels[answer] if gold['expected_status'] == 'matched' else None), key
        assert case['difficulty'] == levels[max(lookup, answer)], key
        return
    if agent == 'recommendation':
        flt = gold['filter']
        count = len(flt['exclude_tags']) + (int(bool(flt['tags'])) if flt['match'] == 'any' else len(flt['tags']))
        count += sum(gold.get(k) is not None for k in ('location', 'cost', 'time', 'hotel_star', 'room_capacity_min'))
        expected = levels[0 if count <= 1 else 1 if count <= 3 else 2]
    else:
        count = sum(r['kind'] == 'hard' for r in gold['gold_spec']['requirements'])
        assert count in (1, 2, 5, 6, 7, 8, 9, 10), key
        expected = levels[0 if count <= 2 else 1 if count <= 6 else 2]
    assert case['condition_count'] == count and case['difficulty'] == expected, key
    assert bool(gold.get('new_tag_reference')) == ('new_tag' in case['features']), key
    assert not gold.get('new_tag_reference') or expected == 'hard', key


async def validate(solve):
    manifest = json.loads((DATASET / 'manifest.json').read_bytes())
    for name, digest in manifest['sha256'].items():
        raw = input_path(name).read_bytes().replace(b'\r\n', b'\n')
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f'Snapshot mismatch: {name}')
    cases, answers = read('cases.jsonl'), read('gold.jsonl')
    assert len(cases) == len(answers) == len({c['query'] for c in cases}) == 120
    assert len({c['case_id'] for c in cases}) == 120
    counts = Counter((c['agent'], c['difficulty']) for c in cases)
    for agent, expected in manifest['distribution'].items():
        assert [counts[agent, level] for level in ('easy', 'medium', 'hard')] == expected
    store = recommendation.catalogue()
    solver_store = Store()
    outcomes = Counter()
    for case, row in zip(cases, answers):
        key = case['case_id']
        assert key == row['case_id'] and case['agent'] == row['agent'], key
        gold = row['gold']
        check_level(case, gold)
        if case['agent'] == 'recommendation':
            for ref in gold.get('new_tag_reference', {}).values():
                expected_ids = {p.id for p in store.by_role('food', schedulable=False)
                                if ref['facility'] in (p.raw.get('facilities') or [])}
                assert set(ref['poi_ids']) == expected_ids, key
            matrix = recommendation.eligibility(store, gold, manifest['current_time'])
            valid = [pid for pid, checks in matrix.items() if all(checks.values())]
            ids = valid[:gold['requested_count']]
            assert recommendation.score(matrix, gold, ids)['passed'], key
            assert not recommendation.score(matrix, gold, ids[:-1])['passed'], key
            outcomes['sufficient_candidates'] += 1
        elif case['agent'] == 'tour_guide':
            ids = gold['expected_poi_ids']
            assert all(pid in store.pois for pid in ids), key
            status = gold['expected_status']
            assert (status == 'not_found') == (not ids), key
            assert status != 'ambiguous' or len(ids) > 1, key
            matches = [dict(poi_id=pid) for pid in ids]
            places = ([dict(status=status, matches=[m]) for m in matches] if status == 'matched'
                      else [dict(status=status, matches=matches)])
            assert tour_guide.score(gold, places)['passed'], key
            outcomes[status] += 1
        else:
            for name, ids in gold['bound_names'].items():
                assert len(ids) == 1 and store.pois[ids[0]].name == name, key
            assert all(r['source_text'] in case['query'] for r in gold['gold_spec']['requirements']), key
            # Keep case-specific room tags out of subsequent checks.
            current_store = Store() if gold.get('new_tag_reference') else solver_store
            if 'may_lanh_trong_phong' in gold.get('new_tag_reference', {}):
                rooms = {pid: {r['room']['room_id'] for r in poi.rooms
                               if 'air_conditioning' in (r['room'].get('facilities') or [])}
                         for pid, poi in current_store.pois.items()}
                refs = gold['new_tag_reference']['may_lanh_trong_phong']
                assert {k: set(v) for k, v in refs.items()} == {k: v for k, v in rooms.items() if v}, key
            context = await planning.gold_context(current_store, gold)
            g, _ = context
            assert not g.unresolved and all('boundary' in a for a in g.areas.values()), key
            if solve:
                model = TripModel(current_store, g, select(current_store, g), mode='strict',
                                  previous=None, seconds=10)
                model.build()
                found = model.solve(first_solution=True)
                if gold['expected_status'] == 'conflict':
                    assert model.status == 'INFEASIBLE', (key, model.status)
                else:
                    assert found and planning.score(current_store, context, model.extract())['final_pass'], key
                outcomes[gold['expected_status']] += 1
            else:
                outcomes['planning_schema'] += 1
    print(dict(outcomes))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--solve', action='store_true')
    asyncio.run(validate(parser.parse_args().solve))
