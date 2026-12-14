"""Publish the parallel single-agent results or verify them offline without cache."""
import argparse
import asyncio
import json

import run
from metrics import single

ROOT = run.HERE / 'result'
OUT = ROOT


def extract(case):
    folder = ROOT / 'cache' / 'parallel' / case['agent'] / 'cache' / 'single' / case['case_id']
    record = run.read(folder / 'result.json')
    row = run.read(folder / 'score.json')
    if record['status'] != 'completed' or row['status'] not in ('passed', 'failed'):
        raise ValueError(case['case_id'])
    result = record['result']
    artifacts = {}
    for task in result['task_results']:
        path = folder / 'tasks' / task['id']
        artifacts[task['id']] = {name: run.read(path / name) for name in (
            'agent1_output.json', 'place_lookup_input.json', 'place_lookup_output.json',
            'spec.json', 'grounding.json', 'candidates.json', 'check.json', 'feasibility.json'
        ) if (path / name).exists()}
    return dict(case=case, routing=result['routing'], task_results=result['task_results'],
                artifacts=artifacts, judgment=run.read(folder / 'judgment.json')
                if case['agent'] in run.JUDGE_KEYS else None, score=row)


async def main(verify):
    manifest, cases, refs = run.dataset('single')
    store = run.recommendation.catalogue()
    rows = []
    for case in cases:
        cid, agent = case['case_id'], case['agent']
        path = OUT / 'cases' / (cid + '.json')
        data = run.read(path) if verify else extract(case)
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
    summary = dict(run.summarize(rows), total_cases=len(cases), manifest=manifest,
                   model=run.execution.AGENT_GEMINI_MODEL, results=rows)
    path = OUT / 'summary.json'
    if verify:
        if run.read(path) != json.loads(json.dumps(summary)):
            raise ValueError('Summary mismatch')
    else:
        run.save_report(path, summary)
    print(len(rows), summary['statuses'], path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true', help='Use only published files and snapshots')
    asyncio.run(main(parser.parse_args().verify))
