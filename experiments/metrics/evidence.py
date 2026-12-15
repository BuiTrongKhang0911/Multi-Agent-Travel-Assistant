"""Project catalogue facts for each specialist without sending raw POI documents."""

import re

COMMON = ('category', 'description', 'facilities', 'activities', 'phone',
          'opening_hours', 'rating', 'star_rating', 'dish_tags', 'visit_duration')
FIELDS = {
    'recommended': COMMON + ('matched_price',),
    'matched': COMMON + ('costs',),
    'ambiguous': (),
}


def pick(data, fields):
    return {k: data[k] for k in fields.split() if data.get(k) is not None}


def price(item):
    out = pick(item, 'amount range unit type currency_code description variant covers')
    if item.get('room'):
        out['room'] = pick(item['room'], 'capacity_adults facilities area_m2')
    return out


def facts(raw, fields, selected):
    out = {key: raw.get(key) for key in ('canonical_name', 'address')}
    for field in sorted(fields):
        data = raw.get(field)
        if field == 'visit_duration':
            data = pick(data or {}, 'min_minutes max_minutes')
        elif field == 'opening_hours':
            data = pick(data or {}, 'weekly_periods')
        elif field == 'rating':
            data = [pick(x, 'source score scale review_count') for x in data or []]
        elif field == 'costs':
            data = [price(x) for x in data or []]
        elif field == 'matched_price':
            data = price(selected.get(field) or {})
        elif field == 'dish_tags':
            data = [t['tag'] for t in (raw.get('dining') or {}).get('dish_tags', [])]
        out[field] = data or None
    if 'matched_price' in fields:
        for key in ('eligible_ticket_options', 'eligible_rooms'):
            if selected.get(key):
                out[key] = [price(option) for option in selected[key]]
                break
    return out


def project(result, store, agent, *, include_sources=False):
    evidence = {}
    for task in result['task_results']:
        if task['agent'] != agent or task['status'] != 'completed':
            continue
        out = task.get('result') or {}
        selected = {p['_id']: p for row in out.get('pois', []) if (p := row.get('poi', row)).get('_id')}
        if agent == 'recommendation':
            targets = dict.fromkeys(selected, 'recommended')
        else:
            targets = {m['poi_id']: place['status'] for place in out.get('places', [])
                       for m in place.get('matches', [])}
        for pid, status in targets.items():
            if pid not in store.pois:
                continue
            raw = store.pois[pid].raw
            if status in FIELDS:
                evidence[pid] = facts(raw, FIELDS[status], selected.get(pid, {}))
            # Preserve attribution when a guide cites the source of visiting hours.
            if include_sources and status == 'matched':
                note = (raw.get('opening_hours') or {}).get('notes')
                answer = (out.get('answer') or '').casefold()
                sources = re.findall(r'\btheo (?:hướng dẫn của |thông tin từ |nguồn )?([\w-]+ [\w-]+)', answer)
                if note and any(source in note.casefold() for source in sources):
                    evidence[pid]['opening_hours_note'] = note
    return evidence
