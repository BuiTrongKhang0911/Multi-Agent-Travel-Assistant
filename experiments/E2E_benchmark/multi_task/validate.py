"""Offline fixture replay for gold binding and metrics, no model calls."""
import asyncio
from collections import Counter
from tempfile import TemporaryDirectory
from pathlib import Path

from run import core, dataset, bind, evaluate, summary, R, G, P


async def check(folder):
    manifest, cases, refs = dataset()
    now = manifest['current_time']
    store = core.recommendation.catalogue()
    rows = []
    for case in cases:
        cid = case['case_id']
        tasks = {}
        for template in refs[cid]:
            agent = template['agent']
            bound = bind(template, tasks, store)
            if not bound:
                assert any(t.get('status') == 'skipped_dependency' or
                           any(p['status'] != 'matched' for p in t['result'].get('places', []))
                           for t in tasks.values()), cid
                tasks[agent] = dict(agent=agent, status='skipped_dependency', result={})
                continue
            gold = bound['gold']
            if agent == R:
                matrix = core.recommendation.eligibility(store, gold, now)
                ids = [k for k, v in matrix.items() if all(v.values()) and k != gold.get('anchor_poi_id')]
                assert len(ids) >= gold['requested_count'], (cid, len(ids))
                pois = [dict(_id=k, canonical_name=store.pois[k].raw['canonical_name'])
                        for k in ids[:gold['requested_count']]]
                output = dict(answer=' '.join(p['canonical_name'] for p in pois), pois=pois,
                              search_results=[dict(target=gold['target'], pois=pois)])
            elif agent == G:
                ids = gold['expected_poi_ids']
                assert all(pid in store.pois for pid in ids)
                groups = [[pid] for pid in ids] if gold['expected_status'] == 'matched' else [ids]
                output = dict(answer='fixture', places=[dict(status=gold['expected_status'],
                              matches=[dict(poi_id=k) for k in group]) for group in groups])
            else:
                # Synthetic central sights for each day, independent of Single results.
                ids = [pid for pid, poi in store.pois.items() if poi.raw['canonical_name']
                       in ('Công viên Tao Đàn', 'Chợ Tân Định', 'Chợ Dân Sinh', 'Chùa Vĩnh Nghiêm',
                           'Công viên Lê Văn Tám', 'Công viên 23 Tháng 9')]
                output = dict(dependency_events=[
                    dict(day=day, kind='sight', start=540+90*j, poi={'_id': ids[2*day-2+j]})
                    for day in range(1, gold['gold_spec']['core']['days']+1) for j in range(2)])
            tasks[agent] = dict(agent=agent, status='completed', result=output)
        row = await evaluate(case, refs[cid], dict(task_results=list(tasks.values())), store, now, folder, True)
        assert all(t['code_pass'] for t in row['tasks'] if t['agent'] != P), cid
        rows.append(row)
    print('Offline cases:', len(rows), Counter(t['agent'] for r in rows for t in r['tasks']))
    assert summary(rows)['missing_upstream'] == 0


if __name__ == '__main__':
    with TemporaryDirectory() as tmp:
        asyncio.run(check(Path(tmp)))
