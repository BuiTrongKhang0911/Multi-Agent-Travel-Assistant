"""Run one sequential E2E worker per specialist, with isolated caches and a combined report."""
import asyncio
from concurrent.futures import ProcessPoolExecutor, wait
from functools import partial
from multiprocessing import get_context
from unittest.mock import patch

if __package__:
    from . import run as runner
else:
    import run as runner

from travel_agent.planning.llm import Gemini
from travel_agent.shared.labels.workers import LabelWorkers


def label_pool(agent, fallback, *, env_file=None):
    # Reserve label slots 1–2 for the judges. Only the benchmark overrides the factory.
    if agent == 'tour_guide':
        return fallback
    slot = {'recommendation': 4, 'planning': 5}[agent]
    return LabelWorkers([Gemini(env_file=env_file or runner.env_path(),
                                api_key_variable=f'GEMINI_LABEL_API_KEY_{slot}')])


def worker(args, agent, ids):
    args.worker = agent
    args.case = ids
    args.out = args.out / 'cache' / 'parallel' / agent
    with patch.object(runner.execution, 'label_workers', partial(label_pool, agent)):
        return asyncio.run(runner.run(args))


def main():
    args = runner.parse_args(__doc__)
    manifest, cases, refs = runner.dataset(args.suite)
    unknown = set(args.case or []) - refs.keys()
    if unknown:
        raise ValueError(f'Unknown cases: {sorted(unknown)}')
    groups = {}
    for case in cases:
        if not args.case or case['case_id'] in args.case:
            groups.setdefault(case['agent'], []).append(case['case_id'])
    for agent, ids in groups.items():
        print(f"{agent}: {len(ids[:args.limit])} cases | {runner.JUDGE_KEYS.get(agent, 'code only')}", flush=True)
    if args.dry_run:
        return 0

    # Only the parent writes the aggregate. Never mix it with sequential results.
    base = args.out / 'cache' / 'parallel'
    marker = base / 'manifest.json'
    summary = args.out / 'single_parallel_summary.json'
    config = dict(dataset=manifest, model=runner.execution.AGENT_GEMINI_MODEL)
    if marker.exists():
        if not args.resume or runner.read(marker) != config:
            raise ValueError('Use --resume for the same dataset or choose another --out.')
    elif summary.exists():
        raise ValueError('Report exists without cache. Choose another --out.')
    else:
        runner.save_report(marker, config)

    reports = {}
    versions = {}
    def publish():
        changed = False
        for agent in runner.AGENTS:
            path = base / agent / 'single_summary.json'
            if not path.exists() or versions.get(agent) == path.stat().st_mtime_ns:
                continue
            versions[agent] = path.stat().st_mtime_ns
            reports[agent] = runner.read(path)['results']
            changed = True
        if changed:
            rows = sorted((row for batch in reports.values() for row in batch
                           if row.get('grounding_version') == runner.final_answer.GROUNDING_VERSION),
                          key=lambda row: row['case_id'])
            runner.save_report(summary, dict(runner.summarize(rows), total_cases=len(refs), results=rows))

    failed = False
    with ProcessPoolExecutor(max_workers=len(groups), mp_context=get_context('spawn')) as pool:
        pending = {pool.submit(worker, args, agent, ids) for agent, ids in groups.items()}
        while pending:
            done, pending = wait(pending, timeout=2)
            publish()
            for job in done:
                failed |= bool(job.result())
    print(summary, flush=True)
    return int(failed)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit('Interrupted. Continue with --resume.')
