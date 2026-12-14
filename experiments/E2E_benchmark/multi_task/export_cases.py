"""Export scored multi-task cases, or replay their scores offline with --verify."""
import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import run

ROOT = Path(__file__).resolve().parent / 'result'
FILES = ('agent1_output.json', 'place_lookup_input.json', 'place_lookup_output.json',
         'spec.json', 'grounding.json', 'candidates.json', 'check.json', 'feasibility.json')
read = run.core.read
save = run.core.save_report


def extract(case, row):
    folder = ROOT / 'cache' / case['case_id']
    record = read(folder / 'result.json')
    if record['status'] != 'completed' or read(folder / 'score.json') != row:
        raise ValueError(case['case_id'])
    result = record['result']
    artifacts = {}
    for task in result['task_results']:
        path = folder / 'tasks' / task['id']
        artifacts[task['id']] = {f: read(path / f) for f in FILES if (path / f).exists()}
    judgments = {a: read(folder / f'{a}_judgment.json') for a in (run.R, run.G)
                 if (folder / f'{a}_judgment.json').exists()}
    return dict(case=case, routing=result['routing'], task_results=result['task_results'],
                artifacts=artifacts, judgment=judgments, score=row)


async def main(verify):
    manifest, cases, refs = run.dataset()
    lookup = {c['case_id']: c for c in cases}
    report = read(ROOT / 'summary.json')
    store = run.core.recommendation.catalogue() if verify else None
    rows = []
    for row in report['results']:
        cid = row['case_id']
        case = lookup[cid]
        target = ROOT / 'cases' / f'{cid}.json'
        if not verify:
            target.parent.mkdir(exist_ok=True)
            save(target, extract(case, row))
        data = read(target)
        if data['case'] != case or data['score'] != row:
            raise ValueError(cid)
        if verify:
            with TemporaryDirectory() as tmp:
                for a in (run.R, run.G):
                    if a in data['judgment']:
                        save(Path(tmp) / f'{a}_judgment.json', data['judgment'][a])
                actual = await run.evaluate(case, refs[cid], data, store,
                                            manifest['current_time'], Path(tmp), True)
                if json.loads(json.dumps(actual)) != row:
                    raise ValueError(f'Score mismatch for {cid}')
        rows.append(row)
    if json.loads(json.dumps(run.summary(rows))) != report:
        raise ValueError('Summary mismatch')
    print('Verified' if verify else 'Exported', len(rows), report['statuses'], report['by_difficulty'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    asyncio.run(main(parser.parse_args().verify))
