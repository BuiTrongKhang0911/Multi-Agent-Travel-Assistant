"""Offline scoring entry points for a single independent pipeline turn."""
from travel_agent.shared.presentation import text as markdown_text
from travel_agent.planning.kb.store import Store


from . import final_answer, planning, recommendation, tour_guide


async def grade(case, reference, result, catalogue, now):
    if (case['case_id'], case['agent']) != (reference['case_id'], reference['agent']):
        raise ValueError('Mismatched case and gold')
    gold = reference['gold']
    agent = case['agent']
    outputs = [task['result'] for task in result.get('task_results', [])
               if task['agent'] == agent and task.get('status') == 'completed']
    if agent == 'tour_guide':
        places = [p for output in outputs for p in output.get('places', [])]
        return dict(tour_guide.score(gold, places), statuses=[p['status'] for p in places])
    if agent == 'recommendation':
        pois = [poi for output in outputs for poi in output.get('pois', [])]
        ids = [poi.get('poi', poi).get('_id') for poi in pois]
        matrix = recommendation.eligibility(catalogue, gold, now)
        report = recommendation.score(matrix, gold, ids)
        groups = [g for output in outputs for g in output.get('search_results', [])]
        consistent = (len(groups) == 1 and groups[0].get('target') == gold['target']
                      and ids == [p['_id'] for p in groups[0]['pois']] and len(ids) == len(set(ids)))
        report['passed'] &= consistent
        report['candidates'] = [
            dict(poi_id=pid, name=catalogue.pois[pid].name if pid in catalogue.pois else None,
                 checks=matrix.get(pid, {'target': False}))
            for pid in ids
        ]
        return report
    if agent != 'planning':
        raise ValueError(agent)
    output = outputs[0] if len(outputs) == 1 else {}
    if gold['expected_status'] == 'conflict':
        status = output.get('planning_status')
        return dict(conflict_detected=status in ('asked_conflict', 'relaxed'),
                    expected_reason=gold['reason'], planning_status=status)
    if gold.get('new_tag_reference'):
        # Gold room labels belong only to the current case.
        catalogue = Store()
    context = await planning.gold_context(catalogue, gold)
    report = planning.score(catalogue, context, output.get('plan'))
    report['passed'] = report['final_pass']
    return report


def review(case, reference, result, evidence, report):
    """Judge only cards from the requested branch. Planning uses its verifier."""
    agent = case['agent']
    if agent == 'planning':
        return None, dict(code_pass=report.get('final_pass', report.get('conflict_detected', False)))
    outputs = [task['result'] for task in result.get('task_results', [])
               if task['agent'] == agent and task['status'] == 'completed']
    answer = '\n\n'.join(out['answer'] for out in outputs if out.get('answer'))
    passed = report['passed']
    if agent == 'recommendation':
        checks = dict(fields=report['fields'], candidates=report['candidates'])
        for candidate in report['candidates']:
            name = candidate['name']
            if not name or not any(form.casefold() in answer.casefold() for form in (name, markdown_text(name))):
                passed = False
    else:
        checks = dict(statuses=report['statuses'], exact_match=bool(report['exact_match']))
        evidence = dict(evidence, lookup=[dict(status=p['status'], ids=[m['poi_id'] for m in p['matches']])
                                         for out in outputs for p in out.get('places', [])])
    payload = final_answer.review_payload(case['query'], answer, evidence, agent=agent,
                                          verified_checks=checks,
                                          answer_requirements=reference['gold'].get('answer_requirements', []))
    return payload, final_answer.score(payload, code_pass=passed)
