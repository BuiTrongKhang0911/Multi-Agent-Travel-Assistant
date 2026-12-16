"""Build the Planning-only cohort and replay cached plans offline."""
import argparse
import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from E2E_benchmark.multi_task import run as multi
from metrics import single, planning

SOURCE = HERE.parent / 'E2E_benchmark'


def digest(path):
    return sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


def planning_digest(path):
    # Preserve the original frozen case hash across the additive routing audit.
    record = json.loads(path.read_bytes())
    record.pop('orchestration_trace', None)
    record['score'].pop('orchestration', None)
    original = json.dumps(record, ensure_ascii=False, indent=2) + '\n'
    return sha256(original.encode()).hexdigest()


def load_input(case):
    """Return only the frozen Planning input. Excludes gold and output schedules."""
    path = SOURCE / case['source']
    if planning_digest(path) != case['sha256']:
        raise ValueError(f"Source changed for {case['case_id']}")
    artifacts = multi.core.read(path)['artifacts'][case['task_id']]
    return dict(request=case['request'], spec=artifacts['spec.json']['spec'],
                grounding=artifacts['grounding.json'], candidates=artifacts['candidates.json'])


async def build(verify):
    store = multi.core.recommendation.catalogue()
    cases, answers, scores, excluded = [], [], [], []
    snapshots = {}
    for suite in ('single_agent', 'multi_task'):
        root = SOURCE / suite
        manifest = multi.core.read(root / 'manifest.json')
        for filename, expected in manifest['sha256'].items():
            if digest(multi.core.input_path(filename)) != expected:
                raise ValueError(filename)
            snapshots[filename] = expected
        for line in (root / 'gold.jsonl').read_bytes().splitlines():
            record = json.loads(line)
            template = next((t for t in record.get('tasks', [record]) if t['agent'] == multi.P), None)
            if not template:
                continue
            cid = record['case_id']
            path = root / 'result' / 'cases' / (cid + '.json')
            data = multi.core.read(path)
            tasks = data['task_results']
            task, = [t for t in tasks if t['agent'] == multi.P]
            if template['gold']['expected_status'] == 'conflict' or task['status'] == 'skipped_dependency':
                excluded.append(dict(source_case_id=cid, reason='conflict' if template['gold']['expected_status']=='conflict'
                                     else 'skipped_dependency'))
                continue
            if task['status'] != 'completed' or not task['result'].get('plan'):
                raise ValueError(cid)
            actual = {t['agent']: t for t in tasks}
            bound = multi.bind(template, actual, store) if template.get('refs') else template
            baseline_id = f'baseline_{len(cases)+1:03d}'
            case = dict(case_id=baseline_id, source_case_id=cid, agent=multi.P, difficulty=data['case']['difficulty'],
                        suite=suite, task_id=task['id'], request=task['request'],
                        source=path.relative_to(SOURCE).as_posix(), sha256=planning_digest(path))
            inputs = load_input(case)
            case['references'] = {k: [dict(poi_id=i, name=store.pois[i].name) for i in ids]
                                  for k, ids in inputs['grounding']['resolved'].items() if k.startswith('ref_')}
            reference = dict(case_id=baseline_id, source_case_id=cid, agent=multi.P, query=bound.get('query', data['case']['query']), gold=bound['gold'])
            score = await single.grade(case, reference, {'task_results':[task]}, store, manifest['current_time'])
            saved = next(t for t in data['score'].get('tasks',[data['score']]) if t['agent']==multi.P)
            if json.loads(json.dumps(score)) != saved['branch']:
                raise ValueError('Cached score mismatch: ' + cid)
            cases.append(case)
            answers.append(reference)
            scores.append(score)
    if len(cases) != 150 or len({c['case_id'] for c in cases}) != 150:
        raise ValueError('Unexpected cohort')
    counts = {key:dict(Counter(c[key] for c in cases)) for key in ('suite','difficulty')}
    report = dict(counts, excluded=excluded, source_hashes=snapshots,
                  cached_planning=planning.aggregate(scores),
                  failed_ids=[c['case_id'] for c,s in zip(cases,scores) if not s['final_pass']])
    for filename, rows in [('cases.jsonl',cases),('gold.jsonl',answers),('manifest.json',report)]:
        path = HERE / filename
        content = (json.dumps(rows, ensure_ascii=False, indent=2) if isinstance(rows,dict)
                   else '\n'.join(json.dumps(r, ensure_ascii=False) for r in rows)) + '\n'
        if verify:
            if path.read_text('utf8') != content:
                raise ValueError(filename)
        else:
            path.write_bytes(content.encode('utf8'))
    print(counts, report['cached_planning'], report['failed_ids'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    asyncio.run(build(parser.parse_args().verify))

