# Multi-task benchmark

Each question contains two or three tasks in one turn. The runner processes one question at a time. Independent tasks within a question follow the backend scheduler.

| Difficulty | Cases | Dependency structure |
| --- | ---: | --- |
| Easy | 30 | Ten independent cases per specialist pair |
| Medium | 46 | Ten independent triples and six cases per directed specialist pair |
| Hard | 54 | Thirty chains, twelve fan-outs, six joins with independent sources and six joins with linked sources |

The suite defines 324 tasks, including six expected dependency skips. Cases 001–032 adapt single-agent scenarios. Cases 033–130 use newly written questions and gold. See the [evaluation guide](../../README.md) for specialist difficulty, metrics and published results.

## Scoring dependencies

The runner matches tasks by specialist. Missing or extra specialists fail the case. A terminal Tour Guide request may be split into multiple completed lookups if each returns matched places. Their combined IDs must pass the same exact-match check, including duplicate detection. Other repeated specialists fail. The evaluator resolves gold references against actual upstream outputs independently of the orchestrator's selections. Positions start at 1 and -1 selects the last item. Schedule references filter by day and sightseeing type before sorting by visit time. Planning placeholders `@0` and `@1` refer to the first two resolved references.

If gold expects an ambiguous or missing source, the dependent task must return `skipped_dependency`. Expected skips count toward correct control flow and are excluded from specialist metrics. Unexpected missing sources fail the case. Only gradable branches contribute specialist scores.

## Run from the repository root

Complete the [E2E setup](../../README.md#e2e) before running the live suite.

```powershell
python -B -X utf8 experiments/E2E_benchmark/multi_task/validate.py
python -B -X utf8 experiments/E2E_benchmark/multi_task/run.py --resume
python -B -X utf8 experiments/E2E_benchmark/multi_task/export_cases.py --verify
```

Validation uses simulated upstream results to check reference binding, candidates and grading. Actual schedules can differ when the upstream POIs change. The runner writes local scores to `runs/summary.json`, checkpoints to `runs/cache/` and case records to `runs/cases/`. The verification command above checks the [published scores](result/summary.json) against the [saved cases](result/cases/). Append `--out experiments/E2E_benchmark/multi_task/runs` to verify your own run.
