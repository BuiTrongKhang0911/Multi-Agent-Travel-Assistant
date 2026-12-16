# Multi-turn benchmark

This suite tests 50 independent Vietnamese conversations. It runs each conversation in order through the backend context manager. Only the current question, the fixed benchmark clock and the history of this conversation enter the pipeline. The evaluator reads the [gold](gold.jsonl) separately.

| Difficulty | Conversations | Turns per conversation | Turns |
| --- | ---: | ---: | ---: |
| Easy | 15 | 2 | 30 |
| Medium | 20 | 3 | 60 |
| Hard | 10 | 4 | 40 |
| Hard | 5 | 5 | 25 |

The [155 messages](cases.jsonl) include 135 single-task, 16 two-task and 4 three-task turns. Gold covers 67 Recommendation tasks, 79 Tour Guide tasks and 33 Planning tasks.

New requests follow the [specialist difficulty rules](../../README.md). Follow-ups may be short because they change existing constraints, select a branch or refer back to an earlier result. Primary scenarios include 9 updates, 5 removals, 8 references, 5 ambiguous lookups, 5 failed lookups with corrections, 6 itinerary edits, 6 topic switches and 6 cross-agent conversations.

## Results and review

[Full results](result/summary.json) cover 50 conversations and 155 turns. All judges have finished.

| Difficulty | Passed | Rate |
| --- | ---: | ---: |
| Easy | 15/15 | 100% |
| Medium | 18/20 | 90% |
| Hard | 13/15 | 86.67% |
| **Total** | **46/50** | **92.00%** |

The original run passed 45 conversations. The opening question in [mt_002](result/cases/mt_002.json) referred to an unspecified city while the gold assumed Ho Chi Minh City. We named the city explicitly and reran both turns with unchanged gold. Both passed.

| Failed case | What went wrong |
| --- | --- |
| [mt_030](result/cases/mt_030.json) | The cafe search used a stop from day two instead of the last attraction on day one. |
| [mt_035](result/cases/mt_035.json) | A follow-up selected Dam Sen instead of Bitexco, the last attraction on day two. |
| [mt_048](result/cases/mt_048.json) | The router treated the theater references as independent searches. The missing anchor affected later turns. |
| [mt_050](result/cases/mt_050.json) | Tour Guide interpreted the requested position again after receiving a selected museum. Later turns used the wrong museum. |

We repeated three answer reviews without regenerating the task answers. For mt_013 and mt_041 the judge received a matching source note when the answer attributed opening hours to a named source. Two decisions remain disputed. In [mt_022](result/cases/mt_022.json) the judge rejected a park within the verified search radius. In [mt_041](result/cases/mt_041.json) it rejected a source attribution present in the opening hours note. The published metrics retain the judge scores. These decisions do not affect the programmatic pass rate.

## Scoring

Each gold turn lists the expected specialist tasks and the requirements in effect after the user's changes. In a reference, turn 0 means the current turn and positive numbers identify earlier turns starting at 1. Position 1 is first and -1 is last. Schedule references select sightseeing events by day and start time. The evaluator derives expected IDs from actual upstream results independently of the router. An unavailable required source fails the dependent check.

The same code checks and branch judges apply as in the other suites. A conversation passes only if every turn passes. A failed check does not stop subsequent turns. Answer Correctness and Groundedness are reported separately for Recommendation and Tour Guide.

## Run from the repository root

Use the Python environment and services described in the [evaluation guide](../../README.md).

```powershell
python -B -X utf8 experiments/E2E_benchmark/multi_turn/run.py --resume
```

Use the same command after interruptions. Add `--case mt_001 mt_025 mt_048` to select whole conversations. Use `--out` for a separate run. Local checkpoints are stored per turn in `result_local/cache/`. Completed conversations are exported to `result_local/cases/` and aggregated in `result_local/summary.json`. A pending judge can reuse the saved pipeline response. The sandbox and runtime labels are shared across the run while chat history resets between conversations.

## Offline checks

```powershell
python -B -X utf8 experiments/E2E_benchmark/multi_turn/run.py --dry-run
python -B -X utf8 experiments/E2E_benchmark/multi_turn/validate.py --solve
python -B -X utf8 experiments/E2E_benchmark/multi_turn/test_resume.py
```

Validation uses simulated upstream selections and checks planning feasibility with CP-SAT. Live results may bind different places. The resume test deliberately interrupts a simulated request and verifies that the previous turn is reused.
