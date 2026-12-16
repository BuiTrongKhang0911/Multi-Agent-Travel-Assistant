"""Verify the published orchestration scores without providers, databases or caches."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from metrics import orchestration as orch


def verify():
    all_scores = []
    for suite in ('single_agent', 'multi_task', 'multi_turn'):
        folder = HERE / suite
        gold = orch.load_gold(folder)
        root = folder / 'result'
        summary = json.loads((root/'summary.json').read_bytes())
        index = {r['case_id']:r for r in summary['results']}
        if set(index)!=set(gold):
            raise ValueError(suite)
        scores = []
        for cid, graph in gold.items():
            case = json.loads((root/'cases'/f'{cid}.json').read_bytes())
            row = case['score']
            if row != index[cid]:
                raise ValueError(cid)
            outputs = case.get('outputs',[case])
            turns = row.get('turns',[row])
            graphs = graph if 'outputs' in case else [graph]
            for n, (expected, turn, _) in enumerate(zip(graphs, turns, outputs, strict=True), 1):
                result = orch.score(expected, outputs[:n])
                if json.loads(json.dumps(result)) != turn['orchestration']:
                    raise ValueError(f'{cid} turn {n}')
                scores.append(result)
            if 'outputs' in case and orch.aggregate(t['orchestration'] for t in turns)!=row['orchestration']:
                raise ValueError(cid)
        if orch.aggregate(scores)!=summary['orchestration']:
            raise ValueError(suite)
        print(suite, summary['orchestration'])
        all_scores.extend(scores)
    print('Overall', orch.aggregate(all_scores))


if __name__ == '__main__':
    verify()
