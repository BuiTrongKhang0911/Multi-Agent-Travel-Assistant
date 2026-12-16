# Planning baseline cohort

This directory indexes 150 Planning executions from the published E2E runs. The unit is a task execution. There are 133 distinct request strings. Some requests recur across scenarios, so these observations should not be described as 150 unique prompts.

| Source | Included | Conflicts excluded | Blocked upstream |
| --- | ---: | ---: | ---: |
| Single agent | 48 | 2 | 0 |
| Multi-task | 102 | 4 | 2 |

The cohort has 30 easy, 54 medium and 66 hard tasks by source difficulty. No multi-turn sessions are needed. All nine failed schedules remain in the comparison. Since inclusion requires a delivered plan, the observed delivery rate is conditional on selection.

## Published results

| Metric | [ReAct one-shot](React_one-shot/result/summary.json) | [LLM-Modulo](LLM_Modulo/result/summary.json) | [DSL + CP-SAT](manifest.json) |
| --- | ---: | ---: | ---: |
| DR | 100% | 100% | 100% |
| EPR micro | 70.12% | 79.09% | 100% |
| EPR macro | 9.33% | 15.33% | 100% |
| LPR micro | 64.44% | 87.25% | 98.95% |
| LPR macro | 51.33% | 68.67% | 94.00% |
| C-LPR | 3.74% | 8.30% | 98.95% |
| **FPR** | **13/150 (8.67%)** | **16/150 (10.67%)** | **141/150 (94.00%)** |

See the [metric definitions](../README.md#metrics) and [difficulty breakdown](../README.md#planning-comparison). LLM-Modulo met every user constraint in 103 cases, but only 16 of those plans also passed every environmental check.

### Methods and limitations

- **ReAct one-shot** can call tools over multiple steps. Its first `finish` action ends the run.
- **LLM-Modulo** checks submitted plans against the trip the model declared. The verifier can give feedback for up to five revisions within the 50-step budget. It has no access to gold. Both baselines have the same 50-step limit.
- **DSL + CP-SAT** uses saved Planning outputs from the E2E runs. The build script regrades them offline. The two baseline agents receive the routed request and available POI references. They do not receive the reference plan, parsed specification or solver candidates.

Both baselines use Gemini Flash Lite. Each saved case records the exact model versions used in that run.

The scores measure complete planning methods on the selected cohort. Repeated requests, selection of delivered plans and the two incomplete handoffs below limit generalization.

## Inputs and scoring

- [cases.jsonl](cases.jsonl) contains only the routed Planning request, resolved reference IDs and names, and provenance. Join cases and gold by case_id (baseline_001 through baseline_150). The source_case_id field identifies the original E2E case.
- Use build.load_input(case) to retrieve the frozen request, parsed spec, grounding and candidate set by task ID. The loader checks the source hash and omits answers and unrelated tasks. Use these inputs for solver comparisons.
- [gold.jsonl](gold.jsonl) is for evaluation only. Expected references are resolved independently from upstream results. In multi_119 and multi_129, the original grounding recorded one of two expected POIs. Do not fill missing inputs from gold.
- [manifest.json](manifest.json) records source hashes, exclusions and the reference system's replayed scores.

Run from the repository root with the backend dependencies installed.

```powershell
python -B -X utf8 experiments/planning_basline/build.py --verify
```

Omit --verify to regenerate the three files from the published E2E artifacts. The script regrades each saved plan against its gold without Gemini or private caches. It rejects any difference from the published branch score.

## Reproduce the two baselines

Both runners read [the frozen snapshot](../data/README.md) directly. They use five parallel batches of 30 requests. Copy `.env.example` to `.env` in this directory once, then set the five Gemini keys. Run these commands from the repository root.

```powershell
python -B -X utf8 experiments/planning_basline/LLM_Modulo/run.py --resume
python -B -X utf8 experiments/planning_basline/React_one-shot/run.py --resume
```

A fresh run backs up existing local results under `runs/backups/`. Use `--resume` to continue a locally initialized run. New runs write checkpoints to `result_local/cases/` and produce `result_local/summary.json` after all 150 cases finish. Use `--out` to choose another directory or `--score-only` to regrade local checkpoints without Gemini.
