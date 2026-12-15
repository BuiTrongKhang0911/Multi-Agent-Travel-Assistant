# End-to-end evaluation

These benchmarks run the backend pipeline directly. Each case starts a fresh conversation. Single-agent cases test one specialist through the router. Multi-task cases also test routing and place handoffs within the same turn. The [multi-turn suite](E2E_benchmark/multi_turn/README.md) adds 50 conversations with 155 messages to test context across turns. None of these suites tests the Android UI.

## Published results

| Suite | Designed | Scored | Passed | Failed | Pass rate among scored cases |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Single agent](E2E_benchmark/single_agent/result/summary.json) | 120 | 120 | 116 | 4 | 96.67% |
| [Multi-task](E2E_benchmark/multi_task/result/summary.json) | 130 | 130 | 114 | 16 | 87.69% |
| [Multi-turn](E2E_benchmark/multi_turn/result/summary.json) | 50 | 50 | 46 | 4 | 92.00% |
| **Total** | **300** | **300** | **276** | **24** | **92.00%** |

Each case has equal weight. A multi-turn case passes only if all turns pass. The 300 cases contain 405 user messages. The [multi-turn report](E2E_benchmark/multi_turn/README.md) documents the corrected question, the four remaining failures and two disputed judge decisions.

The complete multi-task run has 30/30 easy passes, 44/46 medium passes and 40/54 hard passes. After reviewing the initial run, we updated the scorer to accept equivalent split Tour Guide answers. This changed two cases from failed to passed (112 to 114) using the same outputs and judgments.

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

| Metric | Single | Multi-task | Multi-turn |
| --- | ---: | ---: | ---: |
| Recommendation requirement coverage | 97.50% | 96.63% | 96.64% |
| Recommendation precision | 97.50% | 96.31% | 96.27% |
| Tour Guide exact match | 96.67% | 95.37% | 94.81% |
| Planning DR | 100% | 100% | 93.94% |
| Planning EPR micro / macro | 100% / 100% | 100% / 100% | 93.94% / 93.94% |
| Planning LPR micro / macro | 99.26% / 95.83% | 98.81% / 93.14% | 91.98% / 90.91% |
| Planning C-LPR | 99.26% | 98.81% | 91.98% |
| Planning FPR | 95.83% | 93.14% | 90.91% |

**Recommendation.** Precision is the fraction of returned POIs satisfying the requirements. Coverage is the fraction of requirement groups satisfied across all returned POIs. Both are averaged over cases and score zero for empty lists. Count is checked only when specified. Room or ticket conditions must hold on the same option. Passing also requires consistent selections and unique IDs.

**Tour Guide.** Exact match requires the expected status, ID set and result cardinality without duplicates. Ambiguous and missing-place responses each require one lookup result.

**Planning.** DR is the fraction of feasible cases with a delivered plan. EPR checks environmental rules, such as opening hours. LPR checks user constraints. Micro counts individual checks. Macro counts cases passing every check in the group. C-LPR credits satisfied user constraints only in environmentally valid plans, divided by all user constraints across feasible cases. FPR requires both groups to pass. The three suites include 48, 102 and 33 feasible planning tasks respectively. The first two suites separately report two and four detected conflicts.

### Answer evaluation

| Suite | Branch | Reviews | AC | Groundedness |
| --- | --- | ---: | ---: | ---: |
| Single | Recommendation | 40 | 95.00% | 97.40% |
| Single | Tour Guide | 30 | 90.00% | 98.50% |
| Multi-task | Recommendation | 104 | 90.38% | 97.73% |
| Multi-task | Tour Guide | 108 | 91.67% | 96.90% |
| Multi-turn | Recommendation | 67 | 94.03% | 97.01% |
| Multi-turn | Tour Guide | 77 | 93.51% | 98.16% |

Two expected Tour Guide tasks were missing in the multi-turn run. Their turns failed and there were no responses to send for review.

[Branch-specific judges](metrics/final_answer.py) receive the task question, displayed answer, programmatic checks and selected POI evidence. Recommendation includes the selected price and relevant options. Tour Guide uses place facts for matches, names and addresses for ambiguous choices, and lookup status for missing places. Raw gold stays outside the judge prompt.

Answer Correctness (AC) is 1 only when both the code checks and the answer review pass. Groundedness measures the fraction of supported claims per answer. A valid empty claim list scores zero. Planning uses programmatic checks only.

## Run the suites

Follow the [backend setup](../backend/README.md). Run from the repository root with the backend Python environment active. Live runs require MongoDB, Typesense and Gemini keys. The runner builds isolated benchmark data from the snapshot and manifest. Keep the volumes to reuse runtime labels.

```powershell
.\backend\.venv\Scripts\Activate.ps1
python -B -X utf8 experiments/E2E_benchmark/single_agent/run.py --resume
python -B -X utf8 experiments/E2E_benchmark/multi_task/run.py --resume
python -B -X utf8 experiments/E2E_benchmark/multi_turn/run.py --resume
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
