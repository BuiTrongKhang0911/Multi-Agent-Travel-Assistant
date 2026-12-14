# End-to-end evaluation

These benchmarks run the backend pipeline directly. Each case starts a fresh conversation and submits one message. Single-agent cases test one specialist through the router. Multi-task cases also test routing and place handoffs within the same turn. Neither suite measures memory across turns or the Android UI.

## Published results

| Suite | Designed | Scored | Passed | Failed | Pass rate among scored cases |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Single agent](E2E_benchmark/single_agent/result/summary.json) | 120 | 120 | 116 | 4 | 96.67% |
| [Multi-task](E2E_benchmark/multi_task/result/summary.json) | 130 | 114 | 103 | 11 | 90.35% |

The multi-task run is **partial**. All 16 outstanding cases are hard. The scored subset contains 30/30 easy passes, 44/46 medium passes and 29/38 hard passes. The reported rate may change when the remaining cases run.

A pass is determined by code. Answer Correctness and Groundedness are separate measures of the text shown to users. A case can pass the structured checks and still receive a low answer score.

## Dataset design

| [Single-agent cases](E2E_benchmark/single_agent/cases.jsonl) | Easy | Medium | Hard | Total |
| --- | ---: | ---: | ---: | ---: |
| Recommendation | 10 | 15 | 15 | 40 |
| Tour Guide | 10 | 10 | 10 | 30 |
| Planning | 10 | 20 | 20 | 50 |
| Total | 30 | 45 | 45 | 120 |

- **Recommendation** uses 0–1, 2–3 or at least 4 conditions. Required and excluded labels count separately. An OR group counts once. Geography, time, price, star rating and capacity each count as filters. POI type and requested count are separate.
- **Tour Guide** takes the harder of identification and answer content. Canonical names and contact details are easy. Unaccented names, opening hours, costs and visit duration are medium. Misspellings, branch selection by address and detailed explanations are hard. The suite includes 23 matches, 4 ambiguous requests and 3 missing places.
- **Planning** uses 1–2, 5–6 or 7–10 mandatory constraints beyond the core trip details. The 50 cases include 48 feasible trips and 2 deliberate conflicts.
- **Runtime labels** with independent reference sets appear in hard cases. Two recommendation cases cover delivery and air conditioning. Eight planning cases check air conditioning at room level. A run may reuse labels created earlier.

The [multi-task suite](E2E_benchmark/multi_task/README.md) combines these difficulty levels with dependency structures. Easy cases have two independent tasks. Medium cases have three independent tasks or two linked tasks. Hard cases connect three specialists through chains, branches or joins.

## Metrics

The [scorers](metrics/) join cases to gold by case ID. The pipeline receives the query and benchmark clock. Gold, difficulty and feature annotations stay with the evaluator.

| Metric | Single | Multi-task, scored subset |
| --- | ---: | ---: |
| Recommendation requirement coverage | 97.50% | 96.40% |
| Recommendation precision | 97.50% | 96.21% |
| Tour Guide exact match | 96.67% | 95.65% |
| Planning DR | 100% | 100% |
| Planning EPR micro / macro | 100% / 100% | 100% / 100% |
| Planning LPR micro / macro | 99.26% / 95.83% | 99.16% / 95.45% |
| Planning C-LPR | 99.26% | 99.16% |
| Planning FPR | 95.83% | 95.45% |

**Recommendation.** Precision is the fraction of returned POIs satisfying the requirements. Coverage is the fraction of requirement groups satisfied across all returned POIs. Both are averaged over cases and score zero for empty lists. Count is checked only when specified. Room or ticket conditions must hold on the same option. Passing also requires consistent selections and unique IDs.

**Tour Guide.** Exact match requires the expected status, ID set and result cardinality without duplicates. Ambiguous and missing-place responses each require one lookup result.

**Planning.** DR is the fraction of feasible cases with a delivered plan. EPR checks environmental rules, such as opening hours. LPR checks user constraints. Micro counts individual checks. Macro counts cases passing every check in the group. C-LPR credits satisfied user constraints only in environmentally valid plans, divided by all user constraints across feasible cases. FPR requires both groups to pass. The reports cover 48 and 88 feasible cases respectively. Each report separately records two detected conflicts.

### Answer evaluation

| Branch | Single reviews | AC | Groundedness | Multi-task reviews | AC | Groundedness |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Recommendation | 40 | 95.00% | 97.40% | 88 | 92.05% | 97.42% |
| Tour Guide | 30 | 90.00% | 98.50% | 92 | 92.39% | 96.43% |

[Branch-specific judges](metrics/final_answer.py) receive the task question, displayed answer, programmatic checks and selected POI evidence. Recommendation includes the selected price and relevant options. Tour Guide uses place facts for matches, names and addresses for ambiguous choices, and lookup status for missing places. Raw gold stays outside the judge prompt.

Answer Correctness (AC) is 1 only when both the code checks and the answer review pass. Groundedness measures the fraction of supported claims per answer. A valid empty claim list scores zero. Planning uses programmatic checks only.

## Run the suites

Follow the [backend setup](../backend/README.md). Run from the repository root with the backend Python environment active. Live runs require MongoDB, Typesense and Gemini keys. The runner builds isolated benchmark data from the snapshot and manifest. Keep the volumes to reuse runtime labels.

```powershell
.\backend\.venv\Scripts\Activate.ps1
python -B -X utf8 experiments/E2E_benchmark/single_agent/run.py --resume
python -B -X utf8 experiments/E2E_benchmark/multi_task/run.py --resume
```

Use `--dry-run` to validate inputs without model calls, `--limit 3` for a small run or `--case single_001` to select a case. With `--no-judge`, the pipeline still calls Gemini. Resume reuses compatible answers and judgments, including completed failures. Use a fresh output directory with `--out` for an independent run.

For faster single-agent evaluation, use this alternative to the sequential single-agent command.

```powershell
python -B -X utf8 experiments/E2E_benchmark/single_agent/run_parallel.py --resume
```

Each specialist has a separate worker, cache and search index. The workers share the router key. Recommendation and Tour Guide judges use labeling keys 1 and 2. Parallel runtime labeling uses keys 4 and 5. Sequential and parallel caches are separate.

## Inspect and reproduce a score

Open a [single-agent case](E2E_benchmark/single_agent/result/cases/single_001.json) or a [multi-task case](E2E_benchmark/multi_task/result/cases/multi_001.json). Each export includes routing, task outputs, available planner artifacts, judgments and scores. Local caches are excluded from Git.

```powershell
python -B -X utf8 experiments/E2E_benchmark/single_agent/export_single.py --verify
python -B -X utf8 experiments/E2E_benchmark/multi_task/export_cases.py --verify
```

Verification recomputes scores using saved judgments without requesting new answers. Omit `--verify` to publish results from local caches. The single-agent exporter expects the parallel cache. The multi-task exporter follows the scored rows in its summary.
