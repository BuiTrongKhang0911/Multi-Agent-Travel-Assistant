"""Export scored multi-task cases, or replay their scores offline with --verify."""
import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import run

read = run.core.read
save = run.core.save_report


def extract(root, case, row):
    folder = root / 'cache' / case['case_id']
    record = read(folder / 'result.json')
    if record['status'] != 'completed' or read(folder / 'score.json') != row:
        raise ValueError(case['case_id'])
    return run.core.case_record(folder, case, record['result'], row)


async def main(verify, root):
    manifest, cases, refs = run.dataset()
    lookup = {c['case_id']: c for c in cases}
    report = read(root / 'summary.json')
    store = run.core.recommendation.catalogue() if verify else None
    graphs = run.core.orchestration.load_gold(run.HERE)
    rows = []
    for row in report['results']:
        cid = row['case_id']
        case = lookup[cid]
        target = root / 'cases' / f'{cid}.json'
        if not verify:
            target.parent.mkdir(exist_ok=True)
            save(target, extract(root, case, row))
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
                actual['orchestration'] = run.core.orchestration.score(graphs[cid], [data])
                if json.loads(json.dumps(actual)) != row:
                    raise ValueError(f'Score mismatch for {cid}')
        rows.append(row)
    if json.loads(json.dumps(run.summary(rows))) != report:
        raise ValueError('Summary mismatch')
    print('Verified' if verify else 'Exported', len(rows), report['statuses'], report['by_difficulty'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    root = args.out or run.HERE / ('result' if args.verify else 'result_local')
    if not args.verify:
        root = run.core.output_path(root)
    asyncio.run(main(args.verify, root))
