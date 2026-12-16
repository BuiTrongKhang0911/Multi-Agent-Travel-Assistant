"""Run independent LLM-Modulo batches and grade completed predictions offline."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT.parents[1] / 'backend'), str(ROOT.parent), str(ROOT)]
from benchmark_runtime import bind_snapshot, output_path

SNAPSHOT = bind_snapshot(ROOT / '.env')
import agent
from metrics import planning, recommendation
from llm_fallback import FallbackGemini


def records(name):
    rows = [json.loads(line) for line in (ROOT / name).read_bytes().splitlines()]
    by_id = {row['case_id']: row for row in rows}
    if len(rows) != 150 or len(by_id) != 150:
        raise ValueError(name)
    return by_id


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    temp.replace(path)


async def grade(reference, plan):
    store = recommendation.catalogue()
    context = await planning.gold_context(store, reference['gold'])
    # The baseline submits compact plans without derived travel and cost fields.
    return planning.score(store, context, plan, compact=True)


async def worker(number, ids, cases, references, args):
    client = None
    rows = []
    for cid in ids[:args.limit]:
        path = args.out / 'cases' / (cid + '.json')
        case = cases[cid]
        if path.exists():
            result = json.loads(path.read_bytes())
            models = [args.model, args.fallback_model]
            compatible = (result['models'] == models if 'models' in result
                          else result.get('model') in models)
            if (result.get('version') != 3 or result['case'] != case or not compatible
                    or result.get('snapshot') != SNAPSHOT):
                raise ValueError(f'{cid}: incompatible checkpoint, choose another --out')
            mode = 'cached'
        elif args.score_only:
            continue
        else:
            if client is None:
                client = FallbackGemini(
                    args.model, args.fallback_model, env_file=ROOT / '.env',
                    api_key_variable=f'GEMINI_API_KEY_{number}',
                )
            before = client.calls
            query = case['request']
            if case['references']:
                query += '\nPOI đã bàn giao cho yêu cầu này: ' + json.dumps(case['references'], ensure_ascii=False)
            plan, status, history = await agent.run(client, recommendation.catalogue(), query)
            attempts = client.attempts[before:]
            answered = list(dict.fromkeys(a['model'] for a in attempts if a['status'] == 200))
            result = dict(version=3, snapshot=SNAPSHOT, case=case, models=[args.model, args.fallback_model],
                          model='+'.join(answered), attempts=attempts, plan=plan, status=status,
                          calls=client.calls-before, history=history)
            save(path, result)
            mode = status
        report = await grade(references[cid], result['plan'])
        if result.get('score') != report:
            result['score'] = report
            save(path, result)
        rows.append(report)
        print(f"{cid} | {mode} | {'PASS' if report['final_pass'] else 'FAIL'}", flush=True)
    if len(rows) == len(ids):
        save(args.out / f'batch_{number}.json', planning.aggregate(rows))
    return rows


async def main(args):
    cases = records('cases.jsonl')
    references = records('gold.jsonl')
    batches = {i: json.loads((HERE / 'batches' / f'batch_{i}.json').read_bytes()) for i in range(1,6)}
    if (any(len(ids) != 30 for ids in batches.values()) or
            sum(batches.values(), []) != list(cases) or cases.keys() != references.keys()):
        raise ValueError('Invalid batches or gold IDs')
    args.out = output_path(args.out, suite=None if args.score_only else HERE, resume=args.resume)
    selected = [args.batch] if args.batch else list(batches)
    results = await asyncio.gather(*(worker(i, batches[i], cases, references, args)
                                     for i in selected), return_exceptions=True)
    rows = []
    failed = False
    for number, result in zip(selected, results):
        if isinstance(result, Exception):
            failed = True
            print(f'Batch {number} stopped: {type(result).__name__}: {result}. Retry with --resume.')
        else:
            rows.extend(result)
    summary = planning.aggregate(rows)
    if not failed and len(rows) == len(cases):
        save(args.out / 'summary.json', summary)
    return int(failed)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--batch', type=int, choices=range(1,6))
    parser.add_argument('--limit', type=int, choices=range(1,31), default=30)
    parser.add_argument('--model', default='gemini-3.1-flash-lite')
    parser.add_argument('--fallback-model', default='gemini-3.5-flash-lite')
    parser.add_argument('--out', type=Path, default=HERE / 'result_local')
    parser.add_argument('--resume', action='store_true', help='Reuse local checkpoints')
    parser.add_argument('--score-only', action='store_true')
    sys.exit(asyncio.run(main(parser.parse_args())))
