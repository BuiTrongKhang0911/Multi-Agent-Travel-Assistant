"""Sequential conversation benchmark using the production context manager."""
import argparse
import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from E2E_benchmark.multi_task import run as multi
from travel_agent.orchestrator.context.state import history

core = multi.core
R, G, P = core.AGENTS


def dataset():
    manifest = core.read(HERE / 'manifest.json')
    for path, digest in manifest['sha256'].items():
        if sha256(core.input_path(path).read_bytes().replace(b'\r\n', b'\n')).hexdigest() != digest:
            raise ValueError('Snapshot mismatch: ' + path)
    cases, gold = [[json.loads(line) for line in (HERE / file).read_bytes().splitlines()]
                   for file in ('cases.jsonl','gold.jsonl')]
    assert len(cases) == len(gold) == 50
    assert len({q for c in cases for q in c['turns']}) == 155
    for i, (c, g) in enumerate(zip(cases, gold), 1):
        assert c['case_id'] == g['case_id'] == f'mt_{i:03}'
        assert len(c['turns']) == len(g['turns']) == (2 if i<=15 else 3 if i<=35 else 4 if i<=45 else 5)
        for n, tasks in enumerate(g['turns'], 1):
            seen = set()
            for t in tasks:
                assert t['agent'] in core.AGENTS and t['agent'] not in seen
                for ref in t['refs']:
                    k = ref['turn']
                    assert 0 <= k < n and ref['position']
                    assert ref['agent'] in (seen if not k else {x['agent'] for x in g['turns'][k-1]})
                seen.add(t['agent'])
    return manifest, cases, {g['case_id']:g['turns'] for g in gold}


def indexing(n, tasks):
    # A historical reference must identify one unambiguous source task.
    counts = Counter(t['agent'] for t in tasks)
    return {(n,t['agent']): t for t in tasks if counts[t['agent']] == 1}


def report(rows):
    turns = [t for c in rows for t in c['turns']]
    stats = multi.summary(turns)
    return dict(cases=len(rows), turns=len(turns), statuses=dict(Counter(c['status'] for c in rows)),
                orchestration=stats['orchestration'],
                by_difficulty={d:dict(Counter(c['status'] for c in rows if c['difficulty']==d))
                               for d in ('easy','medium','hard')},
                metrics=stats['metrics'], judge_pending=stats['judge_pending'], results=rows)


async def main(args):
    manifest, cases, gold = dataset()
    if args.case:
        if set(args.case)-gold.keys():
            raise ValueError('Unknown conversation')
        cases = [c for c in cases if c['case_id'] in args.case]
    cases = cases[:args.limit]
    if args.dry_run:
        print(len(cases), 'conversations,', sum(len(c['turns']) for c in cases), 'turns')
        return 0
    args.out = core.output_path(args.out, suite=HERE, resume=args.resume)
    cache = args.out / 'cache'
    marker = cache / 'manifest.json'
    config = dict(manifest=manifest, snapshot=core.SNAPSHOT, model=core.execution.AGENT_GEMINI_MODEL)
    if marker.exists():
        if not args.resume or core.read(marker) != config:
            raise ValueError('Use --resume or a fresh --out')
    elif args.out.exists() and any(p != cache/'local-run' for p in args.out.rglob('*') if p.is_file()):
        raise ValueError('Choose an empty --out')
    else:
        cache.mkdir(parents=True, exist_ok=True)
        core.save_report(marker, config)
    store = core.recommendation.catalogue()
    graphs = core.orchestration.load_gold(HERE)
    pipeline = core.Pipeline(cache)
    now = manifest['current_time']
    rows = {p.stem:core.read(p)['score'] for p in (args.out/'cases').glob('mt_*.json')}
    for c in cases:
        cid = c['case_id']
        past, turns, scores, outputs = {}, [], [], []
        for n, query in enumerate(c['turns'], 1):
            uid = f'{cid}_{n:02}'
            folder = cache / uid
            print(f"{cid} {n}/{len(c['turns'])} | {query}", flush=True)
            try:
                result = await pipeline(dict(case_id=uid,query=query), now, memory=history(turns))
                case = dict(c, case_id=uid, query=query)
                score = await multi.evaluate(case, gold[cid][n-1], result, store, now,
                                             folder, args.no_judge, previous=past)
            except (core.GeminiApiError, RuntimeError) as exc:
                print('STOP', type(exc).__name__, getattr(exc,'status_code',''), '| --resume')
                return 1
            turns.append(dict(result, query=query))
            past.update(indexing(n, result['task_results']))
            outputs.append(dict(orchestration_trace=core.orchestration.capture(folder, result),
                                query=query, routing=result['routing'], task_results=result['task_results'],
                                judgments={a:core.read(folder/f'{a}_judgment.json') for a in (R,G)
                                           if (folder/f'{a}_judgment.json').exists()}))
            score['orchestration'] = core.orchestration.score(graphs[cid][n-1], outputs)
            scores.append(score)
            core.save_report(folder/'score.json', score)
            for t in score['tasks']:
                final = t.get('final', {})
                status = 'PASS' if t['code_pass'] else 'FAIL'
                print('|', t['agent'], status, end=' ')
                if 'answer_correctness' in final:
                    print('AC',final['answer_correctness'],'Ground',final['groundedness'],end=' ')
            print('| Turn',score['status'],flush=True)
        status = 'passed' if all(s['status']=='passed' for s in scores) else 'failed'
        rows[cid] = dict(case_id=cid, difficulty=c['difficulty'], pattern=c['pattern'], status=status, turns=scores,
                         orchestration=core.orchestration.aggregate(t['orchestration'] for t in scores))
        (args.out/'cases').mkdir(exist_ok=True)
        core.save_report(args.out/'cases'/f'{cid}.json', dict(case=c,outputs=outputs,score=rows[cid]))
        summary = report([rows[k] for k in sorted(rows)])
        core.save_report(args.out/'summary.json', summary)
        print(cid,status,summary['statuses'],flush=True)
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=HERE / 'result_local')
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--no-judge',action='store_true')
    parser.add_argument('--case',nargs='+')
    parser.add_argument('--limit',type=int)
    sys.exit(core.run_cli(main, parser.parse_args()))
