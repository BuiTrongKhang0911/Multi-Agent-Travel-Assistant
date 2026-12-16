# Travel Assistant experiments

The **thesis-v1.0** release packages the benchmark inputs, evaluation code and published outputs. Start with the question you want to investigate.

| Question | Evaluation | Published result |
| --- | --- | --- |
| Can the assistant complete a request or conversation? | [End-to-end evaluation](#published-e2e-results) | 276 of 300 cases passed |
| Does the router select the right tasks, dependencies and places? | [Orchestration](#orchestration) | 405 turns, 173 of 192 eligible handoffs correct |
| How often do the answer judges agree with controlled references? | [Judge validation](#judge-validation) | 98 of 100 binary decisions correct |
| How does constrained planning compare with tool-using agents? | [Planning comparison](#planning-comparison) | 141 of 150 plans passed for DSL + CP-SAT |

The orchestration analysis and Planning comparison reuse E2E outputs. The judge validation uses a separate synthetic dataset.

[Dataset design](#dataset-design) | [Metrics](#metrics) | [Run the benchmarks](#run-the-benchmarks) | [Verify saved scores](#inspect-and-reproduce-a-score)

## Reproducing the release

To work from the tagged snapshot in a fresh directory, run

```sh
git clone --branch thesis-v1.0 https://github.com/BuiTrongKhang0911/Multi-Agent-Travel-Assistant.git
cd Multi-Agent-Travel-Assistant
```

Each suite keeps its published cases and summary in `result/`. Offline verification recomputes scores from saved outputs. Live runs call Gemini and may produce different answers or scores. The tag preserves the released files, including historical outputs from earlier runner versions.

All six runners write to a Git-ignored `result_local/` beside the published results. Use `--resume` to continue a local run or `--out` to choose a different directory. Starting fresh archives the previous default local run under `runs/backups/`. Runners do not automatically compare scores.

The E2E benchmarks run the backend pipeline directly. Each case starts a fresh conversation. Single-agent cases test one specialist through the router. Multi-task cases also test routing and place handoffs within the same turn. The [multi-turn suite](E2E_benchmark/multi_turn/README.md) adds 50 conversations with 155 messages to test context across turns. None of these suites tests the Android UI.

## Published E2E results

| Suite | Designed | Scored | Passed | Failed | Pass rate among scored cases |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Single agent](E2E_benchmark/single_agent/result/summary.json) | 120 | 120 | 116 | 4 | 96.67% |
| [Multi-task](E2E_benchmark/multi_task/result/summary.json) | 130 | 130 | 114 | 16 | 87.69% |
| [Multi-turn](E2E_benchmark/multi_turn/result/summary.json) | 50 | 50 | 46 | 4 | 92.00% |
| **Total** | **300** | **300** | **276** | **24** | **92.00%** |

Each case has equal weight. A multi-turn case passes only if all turns pass. The 300 cases contain 405 user messages. The [multi-turn report](E2E_benchmark/multi_turn/README.md) documents the corrected question, the four remaining failures and two disputed judge decisions.

### Cases passed by difficulty

| Suite | Easy | Medium | Hard |
| --- | ---: | ---: | ---: |
| Single agent | 30/30 | 44/45 | 42/45 |
| Multi-task | 30/30 | 44/46 | 40/54 |
| Multi-turn | 15/15 | 18/20 | 13/15 |
| **All cases** | **75/75 (100%)** | **106/111 (95.50%)** | **95/114 (83.33%)** |

The hard multi-task group accounts for 14 of the 24 failed cases. Across all conversations, 144 of 155 individual turns passed. A failure early in a conversation can affect later references, so the headline rate counts each conversation once.

After reviewing the initial run, we updated the scorer to accept equivalent split Tour Guide answers. This changed two cases from failed to passed (112 to 114) using the same outputs and judgments.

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

### Multi-turn difficulty

| Level | Conversations | Turns per conversation | Total turns |
| --- | ---: | ---: | ---: |
| Easy | 15 | 2 | 30 |
| Medium | 20 | 3 | 60 |
| Hard | 15 | 4 or 5 | 65 |

Each new request follows the specialist or multi-task criteria for its level. A follow-up can be brief even in a hard case. For example, selecting the second branch requires the assistant to recover the pending lookup and retain the earlier search constraints. The [conversation set](E2E_benchmark/multi_turn/cases.jsonl) also tests corrections after failed lookups, itinerary edits, topic switches and references across agents.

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

### Metric references

- **Planning.** We adapt DR, EPR, LPR, C-LPR and FPR from Shao et al., [ChinaTravel: An Open-Ended Travel Planning Benchmark with Compositional Constraint Validation for Language Agents](https://openreview.net/pdf?id=0YRVlxY9BH) (ICLR 2026). Our [Planning scorer](metrics/planning.py) applies these measures to the Ho Chi Minh City snapshot and the constraints in our gold data. We report deliberate conflicts separately from feasible trips.
- **Orchestration.** We adapt Node F1 and Edge F1 from the TaskEval framework in Shen et al., [TaskBench: Benchmarking Large Language Models for Task Automation](https://proceedings.neurips.cc/paper_files/paper/2024/hash/085185ea97db31ae6dcac7497616fd3e-Abstract.html) (NeurIPS 2024). Our [graph scorer](metrics/orchestration.py) treats specialist tasks as nodes and dependencies as directed edges. We pool counts across turns before computing micro-F1.
- **POI Handoff Exact Match** is specific to this project. It checks whether each dependent task receives exactly the expected place IDs when the source provides enough information to evaluate the handoff.

### Orchestration

Each suite stores an `orchestration` graph in each row of `gold.jsonl`. Single-agent and multi-task cases have one graph. Multi-turn conversations have one graph per user turn, including short edits and clarification replies. The evaluator scores routing separately from the existing specialist and E2E verdicts. These gold annotations were added retrospectively to the published benchmark.

| Suite | Turns | Node micro-F1 | Edge micro-F1 | POI handoff exact match | Unavailable |
| --- | ---: | ---: | ---: | ---: | ---: |
| Single-agent | 120 | 99.17% | N/A | N/A | 0 |
| Multi-task | 130 | 99.69% | 96.64% | 121/131 (92.37%) | 7 |
| Multi-turn | 155 | 99.44% | 96.52% | 52/61 (85.25%) | 2 |
| Overall | 405 | 99.52% | 96.59% | 173/192 (90.10%) | 9 |

- **Nodes** count logical tasks by agent within a turn. Each gold graph contains at most one task per agent. For explicitly allowed splits, distinct Tour Guide requests can count as one task, with disjoint sources when references are required. This metric does not evaluate request wording.
- **Edges** identify the source turn, source agent, destination agent and link type for the current turn. A `modify_turn` continues an earlier task. Each distinct source in `references` supplies a POI. A `reuse` edit retains previous input IDs without requiring a new reference edge.
- **Micro-F1** pools true positives (TP), false positives (FP) and false negatives (FN) over turns before computing `2 TP / (2 TP + FP + FN)`. A zero denominator is reported as N/A. Single-agent cases can incur false edges but none were observed.
- **POI handoff exact match** compares the delivered IDs against the IDs selected from the actual source output by the gold rule. Turns and positions start at 1, with negative positions counting from the end. Planning positions count sightseeing events in time order on the specified day. Each required logical recipient counts once. Missing, extra or duplicate IDs fail. Order is ignored. Split deliveries must also match each source. If the source cannot supply the required POI, the evaluator reports the handoff as unavailable and excludes it from the denominator. This measures selection conditional on available source results.

Published cases include `orchestration_trace` alongside task results and `score.orchestration` for the case. Multi-turn files also store each turn's score under `score.turns` and trace under `outputs`. Each suite pools its counts in `result/summary.json`. To verify all scores offline from the repository root, run

```sh
python -B -X utf8 experiments/E2E_benchmark/verify_orchestration.py
```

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

## Judge validation

The [judge benchmark](LLM_Judge_benchmark/README.md) uses 50 controlled answers per specialist, evenly split between correct and incorrect answers. Answer Correctness accuracy measures agreement with the binary reference. Groundedness mean absolute error (MAE) averages the absolute difference between predicted and reference scores on a 0 to 1 scale. Lower MAE indicates closer agreement.

| Specialist | AC accuracy | Groundedness MAE |
| --- | ---: | ---: |
| Recommendation | 50/50 (100%) | 0.0020 |
| Tour Guide | 48/50 (96%) | 0.0317 |
| [Overall](LLM_Judge_benchmark/result/summary.json) | 98/100 (98%) | 0.0168 |

These figures measure agreement on synthetic examples. They do not estimate agreement with human reviewers on live conversations.

## Planning comparison

The [comparison cohort](planning_basline/README.md) contains **150 delivered Planning tasks** from the E2E reports, with 48 from Single and 102 from Multi-task. Six intentional conflicts and two upstream skips were excluded. There are 133 distinct request strings. The reference system's delivery rate is therefore conditional on selection.

| Method | Easy | Medium | Hard | Passed | FPR |
| --- | ---: | ---: | ---: | ---: | ---: |
| [ReAct one-shot](planning_basline/React_one-shot/result/summary.json) | 11/30 | 2/54 | 0/66 | 13/150 | 8.67% |
| [LLM-Modulo](planning_basline/LLM_Modulo/result/summary.json) | 13/30 | 3/54 | 0/66 | 16/150 | 10.67% |
| [Planning with DSL and CP-SAT](planning_basline/manifest.json) | 30/30 | 53/54 | 58/66 | 141/150 | 94.00% |

ReAct submits its first finished itinerary. LLM-Modulo can revise a proposal using feasibility feedback. The reference pipeline translates the request into a constraint specification and solves it with CP-SAT. All three methods use the same Planning metrics. The [full comparison](planning_basline/README.md#published-results) reports feasibility and request satisfaction for each method. The scores measure each planning method as a whole.

## Run the benchmarks

### First-time setup

Use Python 3.12 and PowerShell from the repository root. The following setup installs the backend packages and verifies the five frozen input files. Offline checks and Planning baselines read the files directly. Live E2E runs also require Docker Compose.

```powershell
python -m venv backend/.venv
.\backend\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
python -B experiments/data/verify.py
```

### E2E

The runner uses Gemini 3.5 Flash Lite and a fixed benchmark clock of 2026-11-25 09:00 UTC+7. The mobile app, API server and PostgreSQL are unnecessary for these tests.

Start Docker, copy the template once and fill in the Gemini keys. All three E2E runners use `experiments/E2E_benchmark/.env`. Label keys 1 and 2 also handle Recommendation and Tour Guide judgments. Keys 3 to 5 are optional.

```powershell
if (!(Test-Path experiments/E2E_benchmark/.env)) {
    Copy-Item experiments/E2E_benchmark/.env.example experiments/E2E_benchmark/.env
}
docker compose -f experiments/compose.yaml up -d --wait
```

[Benchmark Compose](compose.yaml) hosts MongoDB on localhost port 27019 and Typesense on port 18108 with dedicated volumes. The runners read the published ports and local Typesense key directly from Compose. The key is public and intended only for local experiments. Each suite seeds a private database and search index from [the frozen snapshot](data/README.md). To stop the services, run `docker compose -f experiments/compose.yaml down`. Keep the volumes for resume.

Each E2E runner processes one case at a time. Multi-turn conversations also run one turn at a time. Within a case, the backend schedules independent tasks and label workers concurrently, waits for dependencies and runs at most one Planning task at a time. Published single-agent scores came from the earlier parallel runner.

```powershell
python -B -X utf8 experiments/E2E_benchmark/single_agent/run.py --resume
python -B -X utf8 experiments/E2E_benchmark/multi_task/run.py --resume
python -B -X utf8 experiments/E2E_benchmark/multi_turn/run.py --resume
```

Use `--dry-run` to validate inputs without model calls, `--limit 3` for a small run or `--case single_001` to select a case. With `--no-judge`, the pipeline still calls Gemini. Resume reuses compatible answers and judgments, including completed failures. Use a fresh output directory with `--out` for an independent run.

### Judge validation

Fill in the two Gemini keys after copying the template. The two specialist judges run concurrently without Docker.

```powershell
if (!(Test-Path experiments/LLM_Judge_benchmark/.env)) {
    Copy-Item experiments/LLM_Judge_benchmark/.env.example experiments/LLM_Judge_benchmark/.env
}
# Fill in both keys before continuing.
python -B -X utf8 experiments/LLM_Judge_benchmark/run.py --resume
```

### Planning baselines

Both baseline runners default to Gemini 3.1 Flash Lite with Gemini 3.5 Flash Lite as fallback. Published case files record individual model attempts.

Copy the separate template once and fill in the five Gemini keys before launching either method. Each command runs five parallel batches of 30 cases. Run the two commands in sequence to avoid competing for the same keys.

```powershell
if (!(Test-Path experiments/planning_basline/.env)) {
    Copy-Item experiments/planning_basline/.env.example experiments/planning_basline/.env
}
# Fill in the keys before continuing.
python -B -X utf8 experiments/planning_basline/React_one-shot/run.py --resume
python -B -X utf8 experiments/planning_basline/LLM_Modulo/run.py --resume
```

For a smoke test, append `--batch 1 --limit 1`. Each method keeps its own `result_local/cases/` checkpoints and writes `result_local/summary.json` once all 150 cases finish. The baseline directory is spelled `planning_basline` in this repository.

## Inspect and reproduce a score

Open a [single-agent case](E2E_benchmark/single_agent/result/cases/single_001.json) or a [multi-task case](E2E_benchmark/multi_task/result/cases/multi_001.json). Each export includes routing, task outputs, available planner artifacts, judgments and scores. Local caches are excluded from Git.

```powershell
python -B -X utf8 experiments/E2E_benchmark/single_agent/export_single.py --verify
python -B -X utf8 experiments/E2E_benchmark/multi_task/export_cases.py --verify
python -B -X utf8 experiments/LLM_Judge_benchmark/run.py --verify
python -B -X utf8 experiments/planning_basline/build.py --verify
```

The two E2E exporters recompute scores using saved judgments without requesting new answers. The Planning build check verifies the cohort and regrades the 150 reference plans. It does not generate baseline predictions. By default, the E2E exporters read the published results in verification mode. To check a completed local E2E run, also supply `--out` with its `result_local/` path. Exporting from cache without `--verify` targets local runs only.
