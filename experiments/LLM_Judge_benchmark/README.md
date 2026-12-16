# Specialist judge validation

This standalone synthetic benchmark checks the Recommendation and Tour Guide judges used by E2E. Each branch has 50 controlled responses, 25 with AC gold 1 and 25 with AC gold 0. It does not estimate production accuracy or use independent human annotations.

## Run from the repository root

Install the backend requirements. Copy `experiments/LLM_Judge_benchmark/.env.example` to `.env` in the same directory if needed. Fill in both keys. No Docker services are required.

```powershell
python -B -X utf8 .\experiments\LLM_Judge_benchmark\run.py --dry-run
python -B -X utf8 .\experiments\LLM_Judge_benchmark\run.py --resume
```

One worker per branch processes cases sequentially, with a default minimum interval of 7 seconds between case starts per worker. E2E handles provider retries inside a case. A failed worker stops independently. Use the same resume command after resolving quota issues. Running without resume requests fresh judgments. The runner writes `result_local/summary.json`, `result_local/cases/` and `result_local/cache/` directly. Starting a fresh run moves prior local results to `runs/backups/`. Resume continues locally initialized runs. Use a separate `--out` for partial runs. Check completed counts before reporting partial results.

## Design and metrics

`build.py` creates both pairs of JSONL files deterministically from the frozen POI snapshot. Inputs simulate verified checks and use the E2E evidence projection. Lookup failures and ambiguous lists are also simulated. All code gates pass so code cannot force AC to zero. Only the question, answer, evidence, verified checks and requirements go to the original E2E Judge. The model never receives gold annotations.

Gold is generated from the controlled edits. Complete answers are positive. Missing requested details, wrong facts and swapped attributes are negative. A correctly reported unsuccessful lookup or a valid clarification can pass. An omitted detail does not count as a false claim. A recommended identity counts once, while guide headings repeat the requested subject and are excluded. An address or time interval counts as one assertion. Inspect these conventions and the generated claims before using the dataset for research.

- Answer Correctness Accuracy is the fraction of predicted binary AC labels equal to gold. Higher is better.
- Groundedness MAE is the mean absolute difference between predicted and reference supported-claim fractions, computed per response. Lower is better. The judge extracts its own claims. Different segmentation can affect the score.

Both metrics are reported per branch and pooled across completed examples. The log displays predicted values before reference values.

## Retry one case

Run `python -B -X utf8 experiments/LLM_Judge_benchmark/run.py --case tour_guide_028` to request only that case and rebuild the full summary with previously cached reviews. Add `--resume` to skip an already valid review. The standalone judge benchmark allows five format repairs after the initial response. Rejected reviews and validation messages are stored locally under `result_local/cache/rejected/<agent>/<case_id>/`, separate from the accepted cache. HTTP 503 has its own retry budget.

## Published results

The author run is in [result/summary.json](result/summary.json). Each file in [result/cases/](result/cases/) contains the accepted Gemini review and its score. Match the case ID to the appropriate branch's cases.jsonl and gold.jsonl.

From the repository root, verify all 100 published scores offline with no API key or local cache.

```powershell
python -B -X utf8 experiments/LLM_Judge_benchmark/run.py --verify
```

Use `--verify --out experiments/LLM_Judge_benchmark/result_local` to verify a complete local run instead. Optional `--export` rebuilds cases and the summary from a complete output cache. Normal runs already write both.
