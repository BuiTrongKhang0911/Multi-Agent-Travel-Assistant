"""Cheap checks before optimisation. Returns conflicts with concrete options for the user instead of failing
silently later. The solver adds a second, exact check (unsat core over hard requirements)."""
from __future__ import annotations

from dataclasses import dataclass, field

from travel_agent.planning import config
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.text import money


@dataclass
class Report:
    conflicts: list = field(default_factory=list)     # {'ids', 'message', 'options'}
    adjustments: list = field(default_factory=list)   # assumptions applied automatically
    warnings: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.conflicts


def _need(r):
    p = r['params']
    if r['template'] == 'count' and p.get('op') in ('>=', '=='):
        return p['k'] * (len(p.get('scope', {}).get('days') or [1]) if (p.get('scope') or {}).get('per_day') else 1)
    return 0


def check(g, store):
    rep = Report()
    core = g.spec['core']
    hard = g.hard()
    n_days = len(g.days)
    # 1. names
    for r in hard:
        p = r['params']
        for key in ('name', 'first', 'second'):
            if p.get(key) and p[key] in g.unresolved:
                rep.conflicts.append({'ids': [r['id']], 'message': f'Mình không tìm thấy “{p[key]}” trong dữ liệu.',
                                      'options': ['Cho mình tên đầy đủ hoặc địa chỉ', 'Bỏ yêu cầu này']})
    for name, hits in g.ambiguous.items():
        rep.warnings.append(f'“{name}” khớp nhiều nơi ({", ".join(n for _, n in hits[:3])}); mình chọn {hits[0][1]}, nơi khớp tên nhất.')
    # 2. support of label requirements
    for r in hard:
        info = g.support[r['id']]
        need = _need(r)
        if need and info.get('matching', 0) < need:
            m = info.get('matching', 0)
            rep.conflicts.append({'ids': [r['id']],
                                  'message': f'Dữ liệu chỉ có {m} nơi phù hợp với “{r["source_text"]}”, cần {need}.',
                                  'options': [f'Giảm xuống {m}' if m else 'Bỏ yêu cầu này', 'Bỏ yêu cầu này']})
        if r['template'] == 'hotel_star':
            if info['matching'] == 0:
                rep.conflicts.append({'ids': [r['id']], 'message': 'Không có khách sạn nào có hạng sao phù hợp trong dữ liệu.',
                                      'options': ['Chấp nhận khách sạn chưa rõ hạng sao nhưng rating tương đương', 'Bỏ yêu cầu']})
            elif info['verified'] == 0:
                rep.warnings.append('Hạng sao của các khách sạn phù hợp chỉ lấy từ trang tổng hợp, chưa có nguồn đặt phòng xác minh.')
        if r['template'] == 'hotel_has' and info['matching'] == 0:
            rep.conflicts.append({'ids': [r['id']], 'message': 'Không có khách sạn nào có đủ tiện ích bạn yêu cầu.',
                                  'options': ['Bỏ bớt tiện ích', 'Bỏ yêu cầu']})
    # 3. pace capacity
    total_need = sum(_need(r) for r in hard if r['params'].get('target', 'sight') == 'sight'
                     and not (r['params'].get('filter') or {}))
    cap = config.PACE_MAX_VISITS[core['pace']] * n_days
    if total_need > cap:
        if total_need <= config.PACE_MAX_VISITS['packed'] * n_days:
            core['pace'] = 'packed'
            rep.adjustments.append(f'Cần ít nhất {total_need} điểm nên mình tăng nhịp độ lên "dày".')
        else:
            rep.conflicts.append({'ids': [r['id'] for r in hard if _need(r)],
                                  'message': f'{total_need} điểm trong {n_days} ngày vượt sức chứa hợp lý.',
                                  'options': [f'Giảm xuống {config.PACE_MAX_VISITS["packed"] * n_days} điểm', 'Kéo dài chuyến']})
    # 4. direct contradictions: avoid X vs count X >= 1 / visit a place tagged X
    for a in [r for r in hard if r['template'] == 'avoid']:
        if (a['params'].get('filter') or {}).get('area'):
            continue  # the area narrows the filter; let the solver diagnose the full condition and scope
        tags = set((a['params'].get('filter') or {}).get('tags') or [])
        for r in hard:
            if r['template'] == 'count' and r['params'].get('op') in ('>=', '==') and r['params'].get('k', 0) >= 1 \
                    and tags & set((r['params'].get('filter') or {}).get('tags') or []):
                rep.conflicts.append({'ids': [a['id'], r['id']], 'message': f'“{a["source_text"]}” mâu thuẫn với “{r["source_text"]}”.',
                                      'options': ['Giữ yêu cầu thứ nhất', 'Giữ yêu cầu thứ hai']})
            if r['template'] == 'visit':
                for pid in g.resolved.get(r['params'].get('name'), [])[:1]:
                    poi = store.pois[pid]
                    excepted = any(pid in g.resolved.get(n, []) for n in a['params'].get('except_names') or [])
                    from travel_agent.planning.candidates import zone_only
                    if zone_only(a['params'].get('filter'), poi):
                        continue          # the solver keeps the place and picks a ticket without that zone
                    if not excepted and any(poi.labels.get(t) == 'D' for t in tags):
                        a['params'].setdefault('except_names', []).append(r['params']['name'])
                        rep.adjustments.append(f'“{poi.name}” là nơi bạn yêu cầu nên được giữ dù thuộc nhóm bạn muốn tránh.')
    # 5. budget lower bound
    budget = min((r['params']['amount'] for r in hard if r['template'] == 'budget' and r['params']['category'] == 'total'),
                 default=None)
    if budget is not None:
        nights = max(0, n_days - 1)
        cheapest_room = min((min(c['amount'] or 0 for c in h.rooms) for h in store.by_role('lodging') if h.rooms), default=0)
        rooms_needed = -(-g.travelers // 2)
        meals = sum(len(d.meals) for d in g.days)
        cheapest_meal = sorted(f.meal_cost for f in store.by_role('food') if f.serves_main_meal and f.meal_cost)[0]
        must = sum(min((c.get('amount') or 0) for c in store.pois[pid].raw['costs'] if c.get('is_default')) if any(
            c.get('is_default') for c in store.pois[pid].raw['costs']) else 0
            for r in hard if r['template'] == 'visit' for pid in g.resolved.get(r['params']['name'], [])[:1])
        lower = nights * cheapest_room * rooms_needed + meals * cheapest_meal * g.travelers + must * g.travelers
        if lower > budget:
            rep.conflicts.append({'ids': [r['id'] for r in hard if r['template'] == 'budget'],
                                  'message': f'Chi phí tối thiểu ước tính {money(lower)} đã vượt ngân sách {money(budget)}.',
                                  'options': [f'Tăng ngân sách lên khoảng {money(round(lower * 1.3, -4))}', 'Bớt điểm có vé',
                                              'Giảm số ngày']})
    return rep


def options_text(conflicts):
    lines = []
    for c in conflicts:
        lines.append(f'- {c["message"]} Bạn muốn: ' + '; '.join(f'({i + 1}) {o}' for i, o in enumerate(c['options'])))
    return '\n'.join(lines)
