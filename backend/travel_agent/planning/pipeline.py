"""Planning v2 entry point.

    # one request
    python3 -m travel_agent.planning.pipeline --query "..." --out travel_agent/planning/results/demo
    # conversation (each call = one turn; edits keep the previous plan stable)
    python3 -m travel_agent.planning.pipeline --session travel_agent/planning/results/s1 --message "..."
    # batch over a JSON object with a "cases" list of {"case_id": ..., "query": ...} entries
    python3 -m travel_agent.planning.pipeline --queries queries.json \
        --out travel_agent/planning/results/batch [--case case_01]

Flow: parse (LLM) -> decide/ask -> ground (+ new labels) -> feasibility -> candidates -> CP-SAT -> verify -> narrate -> render.
"""
from __future__ import annotations

from travel_agent.poi_identity import poi_identity

import argparse
import asyncio
import copy
import json
import time
from datetime import date
from pathlib import Path

from travel_agent.planning import config, feasibility, present
from travel_agent.planning.candidates import select
from travel_agent.planning.grounding import _name_roles, apply_runtime_filters, ground
from travel_agent.orchestrator.dependencies import DependencyError, reference_context
from travel_agent.planning.kb.store import get_store, store_with_referenced_pois
from travel_agent.planning.llm import Gemini, LLMError, LLMFormatError
from travel_agent.planning.narration import write_narration
from travel_agent.planning.solver import solve_trip
from travel_agent.planning.spec import model, parser
from travel_agent.planning.verify import verify
from travel_agent.shared.poi_resolver.batch import Decisions, resolve_many
from travel_agent.shared.poi_resolver.response import clarification
from travel_agent.shared.poi_resolver.schema import PlaceTarget


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str) + '\n', encoding='utf-8')


def load(path, default=None):
    path = Path(path)
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def link_sights(spec, store, required_ids, exact_sights):
    prefix = 'recommendation.'
    existing_ids = {requirement['id'] for requirement in spec['requirements']}
    while any(identity.startswith(prefix) for identity in existing_ids):
        prefix = '_' + prefix

    names = {}
    requirements = []
    for index, poi_id in enumerate(required_ids, 1):
        key = f'{prefix}poi.{index}'
        names[key] = [poi_id]
        requirements.append({
            'id': key, 'kind': 'hard', 'priority': 3, 'template': 'visit', 'origin': 'recommendation',
            'params': {'name': key, 'target': 'sight'}, 'source_text': f'Ghé {store.pois[poi_id].name}',
        })
    if exact_sights:
        requirements.append({
            'id': f'{prefix}only', 'kind': 'hard', 'priority': 3, 'template': 'only',
            'origin': 'recommendation',
            'source_text': (spec.get('linked_sight_lock') or {}).get('source_text')
            or 'Chỉ tham quan các địa điểm vừa được gợi ý',
            'params': {'target': 'sight', 'filter': {'names': list(names), 'match': 'any'}},
        })
    spec['requirements'].extend(requirements)
    return names, {requirement['id'] for requirement in requirements}


async def resolve_named_places(repo, spec, references, llm, message, trace, session=None):
    session = session if session is not None else {}
    previous = session.get('bindings', {})
    declarations = session.get('declarations', {})
    session.update(unresolved=[], bindings={}, declarations={})
    fixed = {}
    targets = {}
    required = set()
    uses = {}
    for requirement in spec['requirements']:
        for key, role in _name_roles(requirement):
            if key in references:
                continue
            declaration = spec.get('named_places', {}).get(key, {'name': key})
            target = PlaceTarget.model_validate(declaration)
            session['declarations'][key] = target.model_dump()
            if key in previous and declarations.get(key)==target.model_dump():
                fixed[key] = previous[key]
                continue
            targets[key] = target
            # The DSL has already separated each named POI from trip-wide constraints.
            # A near anchor has no inferred type, even when the search is for hotels.
            if role:
                uses.setdefault(target, set()).add(role)
            if requirement['kind'] == 'hard':
                required.add(key)

    async def identify(prompt, payload):
        schema = json.dumps(Decisions.model_json_schema(), ensure_ascii=False)
        system = prompt + '\nOutput JSON Schema:\n' + schema
        for attempt in range(config.LLM_RETRIES + 1):
            try:
                return await llm.json(system, payload, purpose='place_identity', temperature=0)
            except LLMFormatError:
                if attempt == config.LLM_RETRIES:
                    raise
                system += ('\nReturn one valid JSON object. Write Vietnamese text directly in UTF-8 '
                           'and avoid Unicode escape sequences.')

    results = await resolve_many(repo, targets.values(), identify, '', trace, usages=uses)
    bound, pois, questions, warnings = {}, [], [], []
    if fixed:
        selected = {r['poi']['_id']:r['poi'] for r in repo.by_ids(list(fixed.values()))}
        if set(fixed.values())-selected.keys():
            raise DependencyError('Địa điểm cũ không còn trong danh mục, bạn muốn thay bằng điểm nào?')
        pois.extend(selected.values())
        bound.update({k:[pid] for k,pid in fixed.items()})
        session['bindings'].update(fixed)
    for key, target in targets.items():
        choice, matches = results[target]
        if choice.status == 'matched':
            session['bindings'][key] = choice.poi_ids[0]
            bound[key] = choice.poi_ids
            pois.extend(matches)
        else:
            bound[key] = []
            if key in required:
                session['unresolved'].append(dict(key=key, name=target.name, reason=choice.status,
                    matches=[{'_id':poi_identity(p),'name':p['canonical_name'],'address':p.get('address')} for p in matches]))
            messages = questions if key in required else warnings
            messages.append(clarification(target, matches))
    return bound, pois, questions, warnings


async def run_turn(message, folder, *, llm, session=None, oracle_spec=None, interactive=True, seconds=None,
                   prefetch_routes=True, store=None, alternatives=None, required_sight_ids=(), exact_sights=False,
                   narration_query=None, references=None, prepared_references=False, trace=None,
                   poi_repository=None, expanded_candidates=False, prepared_spec=None):
    """One conversation turn. session: dict persisted between turns (spec, plan sights, flags)."""
    store = store if store is not None else get_store()
    session = session if session is not None else {}
    started = time.monotonic()
    summary = {'status': None, 'stage': 'parse'}
    timings = {}
    references = references or {}
    try:
        store.reload_runtime()
        required_ids = list(dict.fromkeys(required_sight_ids))
        if any(poi_id not in store.pois or store.pois[poi_id].role != 'sightseeing' for poi_id in required_ids):
            raise ValueError('Linked sightseeing IDs must exist in the Planning catalogue')
        if required_ids:
            summary['required_sight_ids'] = required_ids
        # 1. parse
        t0 = time.monotonic()
        if prepared_spec is not None:
            spec, attempts = copy.deepcopy(prepared_spec), []
        elif oracle_spec is not None:
            spec, attempts = copy.deepcopy(oracle_spec), []
        else:
            linked_context = reference_context(references)
            for key, entry in references.items():
                if poi := store.pois.get(poi_identity(entry['poi'])):
                    linked_context[key]['poi']['planning_role'] = poi.role
            spec, attempts = await parser.parse(message, store, llm, previous=session.get('spec'),
                                                linked_sights=bool(required_ids),
                                                linked_context=linked_context,
                                                prepared_references=prepared_references, trace=trace, named_lookup=poi_repository is not None)
        timings['parse'] = time.monotonic() - t0
        save(folder / 'spec.json', {'spec': spec, 'attempts': attempts})
        # 2. ask or plan
        if clarification := spec.get('linked_clarification'):
            if references:
                raise DependencyError(clarification, reason='reference_unavailable')
            (folder / 'response.md').write_text(present.render_ask(clarification) + '\n', encoding='utf-8')
            summary.update(status='asked_user', stage='decide')
            return summary, session
        lock = spec.get('linked_sight_lock')
        used_refs = set(lock['refs'] if lock else ())
        used_refs.update(name for requirement in spec['requirements'] for name, _ in _name_roles(requirement))
        store = store_with_referenced_pois(
            store, (entry['poi'] for key, entry in references.items() if key in used_refs),
        )
        if lock:
            required_ids = [poi_identity(references.get(key, {}).get('poi', {})) for key in lock['refs']]
            if len(set(required_ids)) != len(required_ids) or any(
                poi_id not in store.pois or store.pois[poi_id].role != 'sightseeing' for poi_id in required_ids
            ):
                raise DependencyError('Mình chưa có đủ các điểm tham quan đó trong danh mục để xếp lịch.',
                                      reason='reference_unavailable')
            exact_sights = True
            summary['required_sight_ids'] = required_ids
        kind, payload = model.decide(spec, message, asked_before=session.get('asked') or not interactive)
        if kind == 'ask':
            session.update(spec=spec, asked=True)
            text = present.render_ask(payload, spec.get('unsupported') or [])
            (folder / 'response.md').write_text(text + '\n', encoding='utf-8')
            summary.update(status='asked_user', stage='decide')
            return summary, session
        assumptions = payload
        # Core times that limit the trip (flight times, a late start, an early end) become requirements with ids
        # 'core.<slot>': relaxable and nameable in conflicts. The session keeps the parsed spec (`parsed`).
        parsed, spec = spec, model.core_time_requirements(spec)
        session.update(spec=parsed, unresolved=[])
        bound_names, locked_requirements = {}, set()
        if poi_repository is not None:
            from travel_agent.planning.live_candidates import planning_store_for_request
            summary['stage'] = 'place_identity'
            bound_names, named_pois, questions, warnings = await resolve_named_places(
                poi_repository, spec, references, llm, message, trace, session)
            if questions:
                session.update(spec=parsed, asked=True)
                (folder / 'response.md').write_text('\n\n'.join(questions), encoding='utf-8')
                summary.update(status='asked_user', stage='ground', missing=['named_places'])
                return summary, session
            assumptions.extend(warnings)
            summary['stage'] = 'ground'
            await apply_runtime_filters(store, llm, spec['requirements'])
            store = planning_store_for_request(
                poi_repository, store, spec, required_ids, references, session.get('plan_sights') or (),
                expanded=expanded_candidates, named_pois=named_pois,
            )
            summary['catalogue_size'] = len(store.pois)
        if required_ids:
            linked_names, locked_requirements = link_sights(spec, store, required_ids, exact_sights)
            bound_names.update(linked_names)
        for requirement in spec['requirements']:
            for name, role in _name_roles(requirement):
                if name not in references:
                    continue
                poi = store.pois.get(poi_identity(references[name]['poi']))
                if poi is None or (role and poi.role != role):
                    text = 'Mình chưa có đúng loại địa điểm đó trong danh mục xếp lịch. Bạn muốn chọn điểm nào?'
                    (folder / 'response.md').write_text(text + '\n', encoding='utf-8')
                    summary.update(status='asked_user', stage='ground')
                    return summary, session
                bound_names[name] = [poi.id]
                if requirement['kind'] == 'hard':
                    locked_requirements.add(requirement['id'])
        save(folder / 'spec.json', {'spec': spec, 'parsed': parsed, 'attempts': attempts})
        # 3. ground
        summary['stage'] = 'ground'
        t0 = time.monotonic()
        g = await ground(spec, store, llm, bound_names=bound_names, prepare_labels=poi_repository is None)
        g.locked_requirements = locked_requirements
        timings['ground'] = time.monotonic() - t0
        save(folder / 'grounding.json', {'days': [d.__dict__ for d in g.days], 'travelers': g.travelers,
                                         'people': g.people, 'resolved': g.resolved, 'unresolved': g.unresolved,
                                         'ambiguous': g.ambiguous, 'support': g.support, 'areas': g.areas})
        area_questions = []
        for entry in g.areas.values():
            if 'boundary' in entry:
                continue
            name = entry['requested']['name']
            suggestions = ', '.join(entry['suggestions'])
            question = f'Mình chưa xác định được địa giới “{name}”. Bạn ghi rõ tên quận/phường giúp mình nhé.'
            if suggestions:
                question += f' Khu vực gần khớp tên: {suggestions}.'
            if question not in area_questions:
                area_questions.append(question)
        if area_questions:
            session.update(spec=parsed)
            text = present.render_ask('\n'.join(area_questions), spec.get('unsupported') or [])
            (folder / 'response.md').write_text(text + '\n', encoding='utf-8')
            summary.update(status='asked_user', stage='ground', missing=['area'])
            return summary, session
        # 4. feasibility
        summary['stage'] = 'feasibility'
        rep = feasibility.check(g, store)
        assumptions += rep.adjustments
        save(folder / 'feasibility.json', rep.__dict__)
        if rep.conflicts and interactive and not session.get('asked_conflict'):
            session.update(spec=parsed, asked_conflict=True)
            text = present.render_conflicts(feasibility.options_text(rep.conflicts), [], spec)
            (folder / 'response.md').write_text(text + '\n', encoding='utf-8')
            summary.update(status='asked_conflict', stage='feasibility')
            return summary, session
        # 5. candidates
        summary['stage'] = 'candidates'
        t0 = time.monotonic()
        cands = select(store, g)
        timings['candidates'] = time.monotonic() - t0
        save(folder / 'candidates.json', {'sights': [s.id for s in cands.sights], 'foods': [f.id for f in cands.foods],
                                          'hotels': [{'poi_id': h.poi.id, 'name': h.poi.name, 'cost_vnd': h.cost_vnd,
                                                      'rooms': h.rooms, 'violates': h.violates} for h in cands.hotels],
                                          'hotels_relaxed': cands.hotels_relaxed,
                                          'food_violates': cands.food_violates,
                                          'tickets': {f'{k[0]}@{k[1]}': [o.__dict__ for o in v] for k, v in cands.tickets.items()},
                                          'excluded': cands.excluded, 'notes': cands.notes})
        if len(g.days) > 1 and not cands.hotels:
            hotel_ids = [r['id'] for r in g.hard() if r['template'] in ('hotel_star', 'hotel_has')
                         or r['params'].get('target') == 'hotel'
                         or (r['template'] == 'budget' and r['params'].get('category') == 'hotel')]
            text = present.render_conflicts('- Không có khách sạn nào có phòng phù hợp cho đoàn của bạn.',
                                            hotel_ids, spec)
            (folder / 'response.md').write_text(text + '\n', encoding='utf-8')
            summary.update(status='no_hotel', stage='candidates', conflict_ids=hotel_ids)
            session.update(spec=parsed)
            return summary, session
        # 6. roads (Kaggle OSRM, public fallback, haversine estimate last)
        summary['stage'] = 'roads'
        t0 = time.monotonic()
        from travel_agent.planning.kb import travel
        routing = (travel.prefetch(cands.sights + cands.foods + [h.poi for h in cands.hotels])
                   if prefetch_routes else {'backend': 'local_matrix_or_haversine'})
        timings['roads'] = time.monotonic() - t0
        summary['routing'] = dict(routing)
        # 7. solve
        summary['stage'] = 'solve'
        t0 = time.monotonic()
        result = solve_trip(store, g, cands, previous={'sights': session.get('plan_sights')},
                            seconds=seconds, alternatives=alternatives)
        timings['solve'] = time.monotonic() - t0
        if not result['plan']:
            text = present.render_conflicts(feasibility.options_text(rep.conflicts) or '- Không tìm được lịch khả thi.',
                                            result['conflict_ids'], spec)
            (folder / 'response.md').write_text(text + '\n', encoding='utf-8')
            summary.update(status='no_plan', stage='solve', conflict_ids=result['conflict_ids'],
                           solver_runs=result.get('solver_runs'))
            save(folder / 'output.json', result)
            return summary, session
        scheduled_ids = [event['poi_id'] for day in result['plan']['days'] for event in day['events']
                         if event['kind'] == 'sight']
        if required_ids:
            required, scheduled = set(required_ids), set(scheduled_ids)
            if not required <= scheduled or (exact_sights and scheduled != required):
                raise RuntimeError('Solver returned a plan outside the linked sightseeing requirements')
            summary['scheduled_sight_ids'] = scheduled_ids
        # 8. verify, then add optional narration
        summary['stage'] = 'verify'
        check = verify(store, g, result['plan'])
        save(folder / 'output.json', result)
        save(folder / 'check.json', check)
        # Conflict policy: when the solver PROVES the user's own hard requirements contradict each other
        # (strict INFEASIBLE with an unsat core), ask the user which one to drop and show the relaxed plan as a
        # proposal. Non-interactive runs and timeouts (UNKNOWN, no core) return the relaxed plan directly.
        ask_conflict = (result['mode'] == 'relaxed' and result['conflict_ids'] and interactive
                        and not session.get('asked_conflict'))
        if ask_conflict:
            status = 'asked_conflict'
        elif result['mode'] == 'relaxed':
            status = 'relaxed'
        else:
            status = 'complete' if check['all_hard_ok'] and check['environment_ok'] else 'partial'

        warnings = rep.warnings + cands.notes
        narration = None
        if llm is not None and oracle_spec is None:
            t0 = time.monotonic()
            try:
                narration = await write_narration(
                    llm, question=narration_query or message, spec=g.spec, result=result,
                    check=check, status=status, assumptions=[*assumptions, *warnings],
                )
            except (LLMError, TimeoutError, ValueError) as error:
                summary.update(narration_status='fallback', narration_error_type=type(error).__name__)
            else:
                summary['narration_status'] = 'generated'
            timings['narration'] = time.monotonic() - t0

        text = present.render_plan(store, g, result, check, assumptions, warnings, narration=narration)
        if ask_conflict:
            text = (present.render_conflicts(feasibility.options_text(rep.conflicts) or '', result['conflict_ids'], spec)
                    + '\n\n---\n**Phương án gần nhất nếu bạn đồng ý nới yêu cầu:**\n\n' + text)
            session.update(asked_conflict=True)
        (folder / 'response.md').write_text(text + '\n', encoding='utf-8')
        session.update(spec=parsed, asked=True, plan_sights=scheduled_ids)
        summary.update(status=status, stage='done', hard_passed=check['hard_passed'], hard_total=check['hard_total'],
                       hard_unverified=check['hard_unverified'], environment_ok=check['environment_ok'],
                       total_vnd=result['plan']['costs']['total'], solver_status=result['plan']['status'],
                       conflict_ids=result['conflict_ids'], solver_runs=result.get('solver_runs'))
        return summary, session
    except DependencyError as exc:
        summary.update(status='skipped_dependency', dependency_status=exc.status, dependency_reason=exc.reason)
        raise
    except Exception as exc:     # keep batch runs going; the error is in summary.json
        summary.update(status='error', error_type=type(exc).__name__, error=str(exc)[:500])
        return summary, session
    finally:
        summary['wall_seconds'] = round(time.monotonic() - started, 2)
        summary['timings'] = {k: round(v, 2) for k, v in timings.items()}
        summary['llm_calls'] = llm.calls if llm else 0
        save(folder / 'summary.json', summary)


async def run_session(folder, message, args):
    folder = Path(folder)
    session = load(folder / 'session.json', {'turns': 0})
    session['turns'] = session.get('turns', 0) + 1
    turn = folder / f'turn_{session["turns"]}'
    llm = Gemini(args.model)
    summary, session = await run_turn(message, turn, llm=llm, session=session, seconds=args.seconds)
    save(folder / 'session.json', session)
    print((turn / 'response.md').read_text(encoding='utf-8') if (turn / 'response.md').exists() else summary)
    return summary


async def run_batch(args):
    cases = load(args.queries)['cases']
    if args.case:
        cases = [c for c in cases if c['case_id'] in args.case]
    llm = Gemini(args.model)
    rows = []
    for case in cases:
        folder = Path(args.out) / case['case_id']
        if args.resume and (folder / 'summary.json').exists() and load(folder / 'summary.json').get('status') != 'error':
            rows.append({'case_id': case['case_id'], **load(folder / 'summary.json')})
            continue
        print(f'{case["case_id"]} ...', flush=True)
        summary, _ = await run_turn(case['query'], folder, llm=llm,
                                    interactive=False, seconds=args.seconds)
        rows.append({'case_id': case['case_id'], **summary})
        print(f'{case["case_id"]} -> {summary["status"]} ({summary["wall_seconds"]}s)', flush=True)
    save(Path(args.out) / 'batch_summary.json', rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--query')
    mode.add_argument('--queries', type=Path)
    mode.add_argument('--message')
    ap.add_argument('--session', type=Path)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--case', action='append')
    ap.add_argument('--resume', action='store_true')
    ap.add_argument('--seconds', type=float, default=config.SOLVER_SECONDS)
    ap.add_argument('--model', default=config.LLM_MODEL)
    ap.add_argument('--reference-date', default=date.today().isoformat())
    args = ap.parse_args(argv)
    config.REFERENCE_DATE = date.fromisoformat(args.reference_date)
    if args.message:
        if not args.session:
            ap.error('--message needs --session')
        asyncio.run(run_session(args.session, args.message, args))
    elif args.query:
        if not args.out:
            ap.error('--query needs --out')
        llm = Gemini(args.model)
        summary, _ = asyncio.run(run_turn(args.query, Path(args.out), llm=llm, interactive=False, seconds=args.seconds))
        print((Path(args.out) / 'response.md').read_text(encoding='utf-8') if (Path(args.out) / 'response.md').exists() else summary)
    else:
        if not args.out:
            ap.error('--queries needs --out')
        asyncio.run(run_batch(args))


if __name__ == '__main__':
    main()
