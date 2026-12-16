"""Export sequential single-agent results or verify them offline without cache."""
import argparse
import asyncio
import json
from pathlib import Path

import run
from metrics import single



def extract(root, case):
    folder = root / 'cache' / 'single' / case['case_id']
    record = run.read(folder / 'result.json')
    row = run.read(folder / 'score.json')
    if record['status'] != 'completed' or row['status'] not in ('passed', 'failed'):
        raise ValueError(case['case_id'])
    return run.case_record(folder, case, record['result'], row, single_case=True)


async def main(verify, root):
    manifest, cases, refs = run.dataset('single')
    store = run.recommendation.catalogue()
    rows = []
    for case in cases:
        cid, agent = case['case_id'], case['agent']
        path = root / 'cases' / (cid + '.json')
        data = run.read(path) if verify else extract(root, case)
        if case != data['case']:
            raise ValueError(cid)
        ref = refs[cid]
        branch = await single.grade(case, ref, data, store, manifest['current_time'])
        evidence = run.evidence_for(data, store, agent) if agent in run.JUDGE_KEYS else {}
        payload, final = single.review(case, ref, data, evidence, branch)
        variant = 'code'
        if payload:
            judgment = data['judgment']
            variant = 'v8'
            if payload['review_id'] != judgment['review_id'] and agent == 'recommendation':
                # Historical v8 reviews only received the representative price.
                for poi in evidence.values():
                    poi.pop('eligible_rooms', None)
                    poi.pop('eligible_ticket_options', None)
                payload, final = single.review(case, ref, data, evidence, branch)
            elif any('eligible_rooms' in p or 'eligible_ticket_options' in p
                     for p in evidence.values()):
                variant = 'v8_price_options'
            final = run.final_answer.score(payload, judgment, code_pass=final['code_pass'])
        status = 'passed' if final['code_pass'] else 'failed'
        row = data['score']
        if json.loads(json.dumps(run.orchestration.score(ref['orchestration'], [data]))) != row['orchestration']:
            raise ValueError('Orchestration mismatch ' + cid)
        if (row['case_id'], row['agent'], row['status'], row['final']) != (cid, agent, status, final):
            raise ValueError('Score mismatch ' + cid)
        if json.loads(json.dumps(branch)) != row['branch']:
            raise ValueError('Branch mismatch ' + cid)
        if verify:
            if data['review_variant'] != variant:
                raise ValueError(cid)
        else:
            data['review_variant'] = variant
            run.save_report(path, data)
        rows.append(row)
    summary = run.single_summary(rows, len(cases), manifest)
    path = root / 'summary.json'
    if verify:
        if run.read(path) != json.loads(json.dumps(summary)):
            raise ValueError('Summary mismatch')
    else:
        run.save_report(path, summary)
    print(len(rows), summary['statuses'], path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true', help='Use only published files and snapshots')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    root = args.out or run.HERE / ('result' if args.verify else 'result_local')
    if not args.verify:
        root = run.output_path(root)
    asyncio.run(main(args.verify, root))
