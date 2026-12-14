"""User-facing answer. Code builds every fact (times, money, checks); the LLM may only polish wording."""
from __future__ import annotations

from travel_agent.planning import config
from travel_agent.planning.text import money, to_clock

MEAL_VI = {'breakfast': 'Ăn sáng', 'lunch': 'Ăn trưa', 'dinner': 'Ăn tối'}
STATUS_VI = {'pass': 'Đạt', 'fail': 'Chưa đạt', 'unverified': 'Chưa kiểm chứng'}
ZONE_VI = {'khu_nuoc': 'khu nước', 'khu_kho': 'khu khô'}
UNSUPPORTED_VI = {'out_of_scope': 'ngoài phạm vi lịch tham quan', 'service': 'mình không đặt chỗ hay thanh toán',
                  'not_schedulable': 'chưa lập lịch được'}


def _ticket(e):
    variant = e.get('ticket_variant')
    label = {'khu_nuoc': 'vé khu nước', 'khu_kho': 'vé khu khô', 'combo_2_khu': 'combo 2 khu',
             'cong_vao': 'vé cổng', 'toan_bo': 'vé toàn bộ', 'gioi_han': 'vé giới hạn'}.get(variant, 'vé')
    zones = ' và '.join(ZONE_VI[zone] for zone in e.get('ticket_covers') or [] if zone in ZONE_VI)
    price = f'{label} {money(e["cost_vnd"])}' if e['cost_vnd'] else 'miễn phí'
    return price + (f' (vào {zones})' if zones else '') + (' (ước tính)' if e.get('estimate') else '')


def render_plan(store, g, result, check, assumptions, warnings, *, narration=None):
    plan = result['plan']
    lines = []
    if result['mode'] == 'relaxed' and not check['all_hard_ok']:
        lines.append('**Đây là lịch đề xuất nếu bạn đồng ý nới điều kiện.** '
                     'Phần “Kiểm tra yêu cầu” ghi rõ những mục còn thiếu.\n')
    if narration:
        lines.append(narration['intro'] + '\n')
    h = plan.get('hotel')
    if h:
        value, status = h['star']
        star = f'{value} sao' if value else 'chưa rõ hạng sao'
        room = h['room']
        lines.append(f'**Khách sạn:** {h["name"]} ({star}) — {h["rooms"]} phòng × {h["nights"]} đêm, '
                     f'{money(h["cost_vnd"])}' + (' (giá ước tính)' if h['estimate'] else ''))
        description = (room.get('description') or '').strip()
        if description:
            lines.append(f'Phòng: {description}')
    else:
        lines.append('**Chuyến trong ngày, không xếp khách sạn.**')
    for d in plan['days']:
        lines.append(f'\n### Ngày {d["day"]} — {config.WEEKDAY_VI[d["weekday"]]}')
        lines.append(f'- {to_clock(d["leave"])} rời {"khách sạn" if h else "điểm xuất phát"}')
        for e in d['events']:
            travel = f' (đi xe {e["travel_minutes"]} phút)' if e['travel_minutes'] else ''
            if e['kind'] == 'sight':
                onsite = ''
                if e.get('onsite_meals'):
                    onsite = '; ' + ', '.join(MEAL_VI[m].lower() for m in e['onsite_meals']) + ' trong khu'
                lines.append(f'- {to_clock(e["start"])}–{to_clock(e["end"])} **{e["name"]}**{travel} — {_ticket(e)}{onsite}')
            else:
                dishes = ', '.join(e.get('dish_tags')[:3]) if e.get('dish_tags') else ''
                lines.append(f'- {to_clock(e["start"])}–{to_clock(e["end"])} {MEAL_VI[e["kind"]]}: **{e["name"]}**{travel}'
                             f'{" — " + dishes if dishes else ""}, khoảng {money(e["cost_vnd"])} cho cả đoàn')
        lines.append(f'- {to_clock(d["return"])} về {"khách sạn" if h else "kết thúc"}')
        for meal in d['missing_meals']:
            lines.append(f'- Chưa xếp được {MEAL_VI[meal].lower()} trong khung giờ.')
    if narration and narration['highlights']:
        lines.append('\n**Vì sao chọn**')
        lines += [f'- {highlight}' for highlight in narration['highlights']]
    c = plan['costs']
    lines.append('\n**Chi phí ước tính cho cả đoàn:** '
                 f'tổng {money(c["total"])} (khách sạn {money(c["hotel"])}, vé {money(c["tickets"])}, '
                 f'ăn uống {money(c["food"])}, xe {money(c["transport"])}).')
    lines.append('\n**Kiểm tra yêu cầu**')
    lines += requirement_lines(check, g)
    if check['environment_errors']:
        lines.append('\n**Lưu ý về tính khả thi**')
        lines += [f'- {e}' for e in check['environment_errors']]
    notes = [*assumptions, *warnings, *meal_price_assumptions(g)]
    if notes:
        lines.append('\n**Giả định**')
        lines += [f'- {n}' for n in notes]
    unsupported = g.spec.get('unsupported') or []
    if unsupported:
        lines.append('\n**Chưa hỗ trợ**')
        lines += [f'- “{u["source_text"]}”: {UNSUPPORTED_VI.get(u["reason"], u["reason"])}.' for u in unsupported]
    noted = [x for x in g.spec.get('ignored') or [] if x.get('reason') in ('comment', 'instruction')]
    if noted:
        lines.append('\n**Ghi nhận, không phải điều kiện của lịch**')
        lines += [f'- “{x["source_text"]}”' for x in noted]
    for alt in result.get('alternatives') or []:
        names = [e['name'] for d in alt['days'] for e in d['events'] if e['kind'] == 'sight']
        diff = alt['costs']['total'] - c['total']
        lines.append(f'\n**Phương án khác:** {", ".join(names)} — tổng {money(alt["costs"]["total"])} '
                     f'({"+" if diff >= 0 else "−"}{money(abs(diff))}).')
    lines.append('\n_Giờ đi lại là ước tính; giá lấy từ dữ liệu tham khảo, chưa kiểm tra chỗ trống thực tế._')
    return '\n'.join(lines)


def _filter_label(store_tags, flt):
    flt = flt or {}
    parts = list(flt.get('dishes') or []) + [t.replace('_', ' ') for t in flt.get('tags') or []] + list(flt.get('names') or [])
    return ', '.join(parts)


def requirement_lines(check, g):
    """One line per user clause: requirements that come from the same source_text are merged."""
    by_id = {r['id']: r for r in g.requirements}
    groups = {}
    for x in check['requirements']:
        if x['template'] == 'optimize':
            continue
        groups.setdefault(x['source_text'], []).append(x)
    rank = {'fail': 0, 'unverified': 1, 'pass': 2}
    lines = []
    for text, items in groups.items():
        status = min((x['status'] for x in items), key=rank.get)
        details = []
        for x in items:
            label = _filter_label(None, (by_id[x['id']].get('params') or {}).get('filter'))
            if x.get('matched'):
                details.append((f'{label}: ' if label and len(items) > 1 else '') + ', '.join(x['matched']))
            elif x['evidence']:
                details.append((f'{label}: ' if label and len(items) > 1 else '') + x['evidence'])
        conf = ' (nguồn yếu)' if any(x.get('confidence') == 'low' for x in items) else ''
        lines.append(f'- {STATUS_VI[status]}{conf}: “{text}”' + (f' — {"; ".join(details)}' if details else ''))
    return lines


def meal_price_assumptions(g):
    out = []
    for r in g.requirements:
        if r['template'] == 'price_cap' and r['params'].get('target') == 'meal':
            unit = r['params'].get('unit')
            if unit == 'dish':
                out.append(f'“{r["source_text"]}”: mình hiểu là giá một món chính, chưa gồm đồ uống.')
            elif unit == 'person':
                out.append(f'“{r["source_text"]}”: mình hiểu là chi phí một bữa cho mỗi người.')
    return out


def render_ask(text, unsupported=()):
    lines = ['Mình cần thêm thông tin trước khi lập lịch:', text]
    if unsupported:
        lines.append('Lưu ý: ' + '; '.join(f'“{u["source_text"]}” {UNSUPPORTED_VI.get(u["reason"], "")}' for u in unsupported))
    return '\n'.join(lines)


def render_conflicts(options_text, ids, spec):
    by_id = {r['id']: r for r in spec['requirements']}
    head = 'Một số yêu cầu không thể đáp ứng cùng lúc với dữ liệu hiện có:'
    core = ''
    if ids:
        core = '\nCác yêu cầu xung đột: ' + '; '.join(f'“{by_id[i]["source_text"]}”' for i in ids if i in by_id)
    return f'{head}\n{options_text}{core}\nBạn chọn phương án nào để mình lập lịch?'
