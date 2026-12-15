"""LLM-Modulo actions and dialogue over the frozen POI catalogue."""
import tools as policy
from baseline_rules import RULES, area_error, day_requirements
from travel_agent.planning.grounding import _day_windows
import json
from pathlib import Path
import math
import re

from travel_agent.planning import config
from travel_agent.planning.grounding import ground, resolve_name
from travel_agent.planning.llm import LLMFormatError
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.kb import travel
from travel_agent.planning.spec.model import empty_spec
from travel_agent.planning.text import norm
from travel_agent.planning.kb.poi_facts import cost_amount, meal_cost_per_person
from metrics.planning import integer, leg, ticket

TOOL_LIMIT = 12
SCHEMA = """Trả lịch dưới dạng {"hotel":null hoặc {"poi_id":"...","room_index":0,"rooms":1},
"days":[{"day":1,"leave":540,"return":1200,"events":[
{"kind":"sight|breakfast|lunch|dinner","poi_id":"...","start":600,"end":660,"ticket_variant":null}]}]}.
Mọi giờ là số phút từ 00:00. Lịch phải có đủ ngày, hoạt động xếp theo thời gian.
Khách sạn cần cho chuyến nhiều ngày. Mỗi đêm ở cùng khách sạn. Một ngày không khách sạn
bắt đầu ở POI đầu tiên và kết thúc ở POI cuối. Mỗi POI hoạt động chỉ ghé một lần trong chuyến.
Chừa thời gian xe và thêm 7 phút vào cổng trước khi tham quan. Bữa trưa bắt đầu 660–810,
bữa tối 1020–1170, mỗi bữa kéo dài ít nhất 60 phút. Bữa sáng 360–540, 30 phút,
chỉ xếp khi khung ngày bắt đầu trước hoặc lúc 480. So giờ mở cửa cho toàn bộ hoạt động.
Trường ticket_variant là mã gói vé của điểm, null nếu gói vé mặc định có mã null.
Có thể ghi onsite_meals cho điểm có dịch vụ ăn trong khu. Dùng ID thật từ sandbox.
Giá tính bằng VND. Khi inspect một quán, dùng meal_cost_per_person_vnd × số người để dự toán bữa; dish_price_vnd dùng để kiểm tra trần giá mỗi phần. Nếu chưa có dish_price_vnd, dùng chi phí bữa mỗi người như bộ chấm. Giá null là thiếu dữ kiện.
Với điểm tham quan, xem onsite_meals, onsite_dish_tags và onsite_cost_per_person_vnd. Có thể chọn ăn trong khu hoặc ăn ở quán ngoài. Nếu ăn trong khu, thêm onsite_meals vào sự kiện sight, chẳng hạn ["lunch"], và tính chi phí cho cả đoàn. Chỉ làm vậy khi điểm hỗ trợ bữa đó, thời gian tham quan giao với khung bữa đủ để ăn, và tổng thời lượng tham quan ít nhất bằng thời lượng ăn cộng 30 phút. Mỗi bữa chỉ tính một lần.
Đối với chuyến có khách sạn, dùng route cho cả chặng rời và về khách sạn. radius_km của nearby vẫn là khoảng cách đường chim bay; route mới trả thời gian đường bộ."""
TOOLS = """Mỗi lượt trả JSON có đúng một hành động:
{"action":"search","role":"sightseeing|food|lodging","query":"tên hoặc từ khóa (có thể rỗng)","page":1}
{"action":"lookup_name","role":"sightseeing|food|lodging","name":"POI name or alias"}
{"action":"filter_labels","role":"sightseeing|food|lodging","tags":[],"dishes":[],"match":"any|all","page":1}
{"action":"nearby","role":"sightseeing|food|lodging","anchor_id":"POI ID","radius_km":3,"tags":[],"dishes":[],"match":"any|all","page":1}
{"action":"set_trip","days":2,"adults":2,"children_ages":[7],"seniors":0,"start_weekday":"saturday hoặc null"}
{"action":"new_tag","role":"sightseeing|food|lodging","key":"snake_case","vi":["synonym"],"definition":"criterion to verify"}
{"action":"inspect","ids":["ID1","ID2"]}
{"action":"route","ids":["ID1","ID2","ID3"]}
{"action":"ask_user","question":"A question about missing trip information"}
{"action":"report_conflict","explanation":"Explain which user requirements conflict"}
{"action":"finish","plan":{...}}
set_trip: tự đọc tin nhắn của khách rồi khai báo số ngày, số người lớn, tuổi từng trẻ em, số người cao tuổi, thứ bắt đầu
(null nếu khách không nói). Gọi trước inspect, route và finish; gọi lại khi tin nhắn mới đổi số ngày hoặc đoàn.
Giá vé, tiền xe và giờ mở cửa theo ngày tính theo khai báo này.
new_tag không tính vào số bước.
search trả danh sách tối đa 12 mục. inspect trả dữ kiện chi tiết theo ngày của chuyến và gói vé.
Use lookup_name for a named POI. Check the returned names, since approximate matches are possible.
Use inspect for addresses, descriptions, activities, facilities and room amenities.
Use keys in dishes for dishes and dish groups, and tags for other labels. Members illustrate group membership.
Use filter_labels for the exact tag keys or dish groups listed below. Use all for AND on the same POI, any for OR.
If no existing label expresses a criterion, use new_tag, then use the returned key with filter_labels or nearby.
For a hotel, restaurant or attraction around a named place, call lookup_name first, confirm the intended result,
then pass its ID as anchor_id to nearby. Supply the requested radius in km. You may combine nearby with tags
and dishes. The radius uses straight-line distance. Use route to verify driving time instead.
Use search and inspect to explore names or facts when needed. Ask the user if essential information is missing.
Use report_conflict only when you can explain the specific incompatible requirements.
route trả phút xe và tiền xe giữa từng cặp ID liên tiếp, tính cho cả đoàn.
Khi sắp hết lượt, dùng finish với lịch tốt nhất đã có. Trả plan null nếu không lập được lịch."""



def label_catalog(store):
    """Expose label meanings without assignments or evaluation data."""
    fields = ('name_vi', 'vi', 'definition', 'members', 'scope')
    catalog = {}
    for target, role in labels.ROLE_OF_TARGET.items():
        catalog[role] = {}
        for key in sorted(labels.tag_keys(store, target)):
            info = labels.tag_info(store, target, key)
            entry = {field: info[field] for field in fields if info.get(field)}
            if target == 'meal' and key in store.dish_groups:
                entry['members'] = store.dish_groups[key]
            catalog[role][key] = entry
    catalog['dishes'] = sorted(store.dish_tags | set(store.dish_groups))
    return catalog


def _search(store, role, query, page):
    if role not in ('sightseeing', 'food', 'lodging') or not isinstance(query, str) or not integer(page) or page < 1:
        return {'error': 'role, query hoặc page không hợp lệ'}
    terms = set(norm(query).split())
    pool = [p for p in store.by_role(role) if role != 'food' or p.serves_main_meal]

    def rank(p):
        name = norm(p.name)
        info = norm(' '.join([p.name, p.category, *p.labels, *p.dish_tags]).replace('_', ' '))
        phrase = bool(terms and norm(query) in name)
        return phrase, len(terms.intersection(info.split())), p.quality, p.id

    ordered = sorted(pool, key=rank, reverse=True)
    return _page(ordered, page)


def _page(ordered, page=1, distances=None):
    offset = (page - 1) * TOOL_LIMIT
    return {'results': [{'id': p.id, 'name': p.name, 'type': p.category, 'quality': p.quality,
                         **({'distance_km': round(distances[p.id], 3)} if distances is not None else {})}
                        for p in ordered[offset:offset + TOOL_LIMIT]], 'more': offset + TOOL_LIMIT < len(ordered)}


def _filter_labels(store, role, target, action):
    tags = action.get('tags', [])
    dishes = action.get('dishes', [])
    match = action.get('match', 'any')
    page = action.get('page', 1)
    area = action.get('area')
    if problem := area_error(area):
        return problem
    nearby = action.get('action') == 'nearby'
    if (not all(isinstance(items, list) and all(isinstance(item, str) for item in items)
                for items in (tags, dishes))
            or match not in ('all', 'any') or not integer(page) or page < 1 or (not nearby and not (tags or dishes or area))):
        return {'error': 'Expected at least one tag, dish or area, match any/all, and a positive page.'}
    allowed_tags = labels.tag_keys(store, target)
    allowed_dishes = store.dish_tags | set(store.dish_groups) if target == 'meal' else set()
    if set(tags) - allowed_tags or set(dishes) - allowed_dishes:
        return {'error': 'Unknown or wrong-role label.',
                'valid_tags': sorted(allowed_tags), 'valid_dishes': sorted(allowed_dishes)}
    flt = {'area': area, 'tags': tags, 'dishes': dishes, 'match': match}
    if target == 'meal':
        flt['dishes'] = list(dict.fromkeys(dishes + [k for k in tags if k in allowed_dishes]))
        flt['tags'] = [k for k in tags if k not in allowed_dishes]
    hits = [p for p in store.by_role(role)
            if (role != 'food' or p.serves_main_meal)
            and any(labels.matches(store, target, p, flt, room=room)
                    for room in (p.rooms if role == 'lodging' else [None]) or [None])]
    if not nearby:
        return _page(sorted(hits, key=lambda p: (-p.quality, p.id)), page)
    anchor_id = action.get('anchor_id')
    anchor = store.pois.get(anchor_id) if isinstance(anchor_id, str) else None
    radius = action.get('radius_km')
    if (anchor is None or type(radius) not in (int, float)
            or not 0 < radius < math.inf):
        return {'error': 'Expected an existing anchor_id and a positive, finite radius_km.'}
    distances = {p.id: travel.haversine_km((anchor.lat, anchor.lon), (p.lat, p.lon))
                 for p in hits if p.id != anchor.id}
    within = [p for p in hits if p.id in distances and distances[p.id] <= radius]
    ordered = sorted(within, key=lambda p: (distances[p.id], -p.quality, p.id))
    return _page(ordered, page, distances)


def _describe(poi, g, days):
    facts = dict(id=poi.id, name=poi.name, role=poi.role, type=poi.category, lat=poi.lat, lon=poi.lon)
    for field in ('address', 'description', 'facilities', 'activities'):
        facts[field] = poi.raw.get(field)
    if poi.role == 'lodging':
        # Same evidence the grader checks: hotel tags on the record, room tags on each room option.
        facts.update(star=poi.star, labels=[k for k, rel in poi.labels.items() if rel == 'D'],
                     rooms=[{'room_index': i, 'price': cost_amount(r),
                             **{k: v for k, v in r['room'].items() if k != 'labels'},
                             'labels': sorted({k for k, rel in labels.room_labels(r).items() if rel == 'D'}
                                              | {k for k, rooms in poi.runtime_rooms.items() if rooms.get(i) == 'D'})}
                            for i, r in enumerate(poi.rooms)])
    else:
        facts['hours'] = {day.index: poi.intervals(day.weekday) for day in days}
    if poi.role == 'food':
        amount, basis = meal_cost_per_person(poi.raw)
        facts.update(labels=[k for k, rel in poi.labels.items() if rel == 'D'],
                     meal_cost_per_person_vnd=amount, meal_cost_basis=basis,
                     dish_price_vnd=poi.dish_price, meal_periods=poi.meal_periods, dishes=poi.dish_tags)
    if poi.role == 'sightseeing':
        facts.update(labels=[k for k, rel in poi.labels.items() if rel == 'D'],
                     onsite_meals=poi.onsite_meals,
                     onsite_dish_tags=(poi.raw.get('onsite_dining') or {}).get('dish_tags') or [],
                     onsite_cost_per_person_vnd=poi.onsite_cost,
                     onsite_cost_for_party_vnd=round(poi.onsite_cost * g.travelers) if poi.onsite_cost is not None else None,
                     tickets={})
        variants = {r.get('variant') for r in poi.raw.get('costs', [])
                    if r.get('type') in ('entrance', 'performance')}
        for day in days:
            facts['tickets'][day.index] = [
                {'variant': v, 'party_cost': choice['total_vnd'], 'covers': choice['covers'],
                 'minutes_range': poi.duration_for(v)}
                for v in sorted(variants, key=lambda v: v or '') if (choice := ticket(poi, day, g, v))]
    return facts


NEEDS_TRIP = {'error': 'Chưa có chuyến. Gọi set_trip (số ngày, đoàn) theo tin nhắn của khách trước.'}


def observation(store, context, action):
    """context = (grounded trip, days) built from the agent's own set_trip, or None before it is declared."""
    kind = action.get('action')
    g, days = context if context else (None, None)
    if kind == 'search':
        return _search(store, action.get('role'), action.get('query', ''), action.get('page', 1))
    if kind in ('lookup_name', 'filter_labels', 'nearby'):
        role = action.get('role')
        target = next((t for t, r in labels.ROLE_OF_TARGET.items() if r == role), None)
        if target is None:
            return {'error': 'Expected role sightseeing, food, or lodging.'}
        if kind in ('filter_labels', 'nearby'):
            return _filter_labels(store, role, target, action)
        name = action.get('name')
        page = action.get('page', 1)
        if not isinstance(name, str) or not name.strip() or not integer(page) or page < 1:
            return {'error': 'Expected a POI name and a positive page.'}
        hits, _ = resolve_name(store, name, role)
        return _page([p for p in hits if p.role == role and p.schedulable], page)
    ids = action.get('ids')
    if kind not in ('route', 'inspect') or not isinstance(ids, list) or not 1 <= len(ids) <= TOOL_LIMIT:
        return {'error': 'hành động hoặc danh sách ID không hợp lệ'}
    if any(not isinstance(pid, str) or pid not in store.pois for pid in ids):
        return {'error': 'một hoặc nhiều POI ID không tồn tại'}
    if g is None:
        return NEEDS_TRIP
    pois = [store.pois[pid] for pid in ids]
    if kind == 'inspect':
        return [_describe(p, g, days) for p in pois]
    try:
        return [{'from': a.id, 'to': b.id, 'minutes': minutes, 'fare': fare, 'distance_km': km}
                for a, b in zip(pois, pois[1:]) for minutes, fare, km in [leg(a, b, g.travelers)]]
    except travel.MissingRouteError as exc:
        return {'error': str(exc)}


async def _new_tag(store, llm, action):
    role = action.get('role')
    target = next((target for target, value in labels.ROLE_OF_TARGET.items() if value == role), None)
    key, vi, definition = (action.get(field) for field in ('key', 'vi', 'definition'))
    if (target is None or not isinstance(key, str) or not re.fullmatch(r'[a-z0-9_]+', key)
            or not isinstance(vi, list) or not all(isinstance(text, str) for text in vi)
            or not isinstance(definition, str) or not definition.strip()):
        return {'error': 'Expected a valid role, snake_case key, list of synonyms, and definition.'}
    allowed = labels.tag_keys(store, target)
    if key not in allowed and (key in store.all_sight_tags() or key in store.hotel_tags):
        return {'error': 'That tag key belongs to another POI role. Choose a different key.'}
    if key in allowed:
        return {'tag': key, 'role': role}
    if key in store.runtime_tags:
        return {'error': 'Tag belongs to a different role.'}
    definition = dict(key=key, vi=vi, name_vi=next(iter(vi), key), definition=definition)
    pool = store.by_role(role, schedulable=False)
    decisions = await labels.label_pool(llm, definition, pool, role == 'lodging', key)
    if not decisions:
        return {'error': 'No tag evidence.'}
    store.runtime_tags[key] = dict(definition, role=role)
    for poi in pool:
        decision = decisions.get(poi.id)
        if decision:
            poi.labels[key] = decision['relation']
            if decision.get('rooms'):
                poi.runtime_rooms[key] = {i: 'D' for i in decision['rooms']}
    if key not in labels.tag_keys(store, target):
        return {'error': 'No candidate evidence was found to register this tag.'}
    return {'tag': key, 'role': role, 'next_action': 'Use this tag in filter_labels or nearby.'}


async def _set_trip(store, state, action):
    """The agent reads the message and declares the trip. Tools and the verifier use this declaration, never the
    benchmark's gold, so a baseline has to understand the request like Planning does."""
    days, adults, seniors = action.get('days'), action.get('adults'), action.get('seniors', 0)
    ages, weekday = action.get('children_ages', []), action.get('start_weekday')
    if (not integer(days) or not 1 <= days <= 10 or not integer(adults) or adults < 0 or not integer(seniors)
            or seniors < 0 or not isinstance(ages, list) or not all(integer(a) and 0 <= a < 18 for a in ages)
            or weekday not in (None, *config.WEEKDAYS) or adults + seniors + len(ages) < 1
            or adults + seniors + len(ages) > 10):
        return {'error': 'Expected days 1-10, adults >= 0, seniors >= 0, children_ages as ages 0-17, at least one '
                         'traveller, and start_weekday monday..sunday or null.'}
    spec = empty_spec()
    spec['core'].update(days=days, start_weekday=weekday or config.DEFAULT_WEEKDAY,
                        party={'adults': adults, 'seniors': seniors, 'students': 0,
                               'children': [{'age': a, 'height_cm': None} for a in ages]})
    try:
        spec['requirements'] = day_requirements(days, action.get('windows', []))
    except ValueError as error:
        return {'error': str(error)}
    g = await ground(spec, store, None)
    bounds = _day_windows(spec['core'], spec['requirements'], defaults_as_bounds=False)
    windows = [dict(day=d.index, leave_after=d.start, return_before=d.end, required_meals=gday.meals)
               for d, gday in zip(bounds, g.days)]
    state['trip'] = {'windows': windows, 'days': days, 'adults': adults, 'seniors': seniors, 'children_ages': list(ages),
                     'start_weekday': weekday or config.DEFAULT_WEEKDAY}
    state['context'] = (g, g.days)
    return {'trip': state['trip'], 'travellers': g.travelers}


class Budget:
    """Steps of one case, shared by all its messages. new_tag does not use a step (the agent still has to ask for
    it, at most `labels` times per case) and the Gemini calls that label places are counted apart."""

    def __init__(self, steps, labels=8):
        self.steps, self.labels, self.label_calls = steps, labels, 0


MAX_USER_REPLIES = 2
MAX_FORMAT_RETRIES = 3
USER_REPLY = {
    'ask_user': ('Người dùng trả lời: mọi thông tin mình có đã nằm trong yêu cầu ban đầu, nhắc lại nguyên văn: "{message}". '
                 'Đừng hỏi thêm. Chỗ nào chưa nói rõ thì bạn tự chọn phương án hợp lý, rồi nộp lịch đầy đủ bằng finish.'),
    'report_conflict': ('Người dùng trả lời: mình giữ nguyên yêu cầu ban đầu: "{message}". '
                        'Hãy nộp lịch bằng finish, thỏa nhiều yêu cầu nhất có thể.'),
}
FORMAT_ERROR = {'error': 'Phản hồi không phải một JSON object hợp lệ. Trả đúng một JSON object chứa đúng một hành động, '
                         'không thêm văn bản hay hành động nào khác.'}
async def run(llm, store, query, allowance=50, revisions=5):
    method = 'llm-modulo'
    state = {'trip': None, 'context': None}
    budget = Budget(allowance)
    variant = Path(__file__).with_name('prompt.md').read_text(encoding='utf-8')

    async def lookup(action):
        if action.get('action') == 'set_trip':
            return await _set_trip(store, state, action)
        if action.get('action') == 'new_tag':
            before = getattr(llm, 'calls', 0)
            result = await _new_tag(store, llm, action)
            budget.label_calls += getattr(llm, 'calls', 0) - before
            return result
        return observation(store, state['context'], action)

    system = '\n\n'.join(['Bạn là agent lập lịch nội thành TP.HCM.', SCHEMA, TOOLS, RULES, variant])
    system += "\n\nLabel catalog: " + json.dumps(label_catalog(store), ensure_ascii=False)
    history = []
    best_plan, best_rank, checks, used = None, None, 0, 0
    replies = format_errors = 0
    while budget.steps > 0 and used < allowance:
        left = min(budget.steps, allowance - used)
        user = json.dumps({'query': query, 'remaining_steps': left, 'history': history}, ensure_ascii=False)
        if left == 1:
            user += '\nĐây là lượt cuối. Trả action finish.'
        try:
            action = await llm.json(system, user, purpose=method, temperature=0)
        except LLMFormatError:
            if format_errors >= MAX_FORMAT_RETRIES:
                raise
            format_errors += 1                     # the broken answer costs a step, the agent may try again
            budget.steps -= 1
            used += 1
            history.append({'observation': FORMAT_ERROR})
            continue
        if isinstance(action, dict) and 'action' not in action and (isinstance(action.get('days'), list)
                                                                   or isinstance(action.get('plan'), dict)):
            # The model often answers with the plan alone, without {"action": "finish", "plan": ...}.
            action = {'action': 'finish', 'plan': action.get('plan') if isinstance(action.get('plan'), dict) else action}
        if isinstance(action, dict) and action.get('action') == 'new_tag' and budget.labels > 0:
            budget.labels -= 1                     # asking for a label is free; the labelling itself is not a step
            history.append({'action': action, 'observation': await lookup(action)})
            continue
        budget.steps -= 1
        used += 1
        if not isinstance(action, dict):
            history.append({'observation': {'error': 'cần một JSON object'}})
            continue
        if action.get('action') in ('ask_user', 'report_conflict'):
            kind = action['action']
            field = 'question' if kind == 'ask_user' else 'explanation'
            message_text = action.get(field)
            if isinstance(message_text, str) and message_text.strip():
                history.append({'action': action})
                if replies < MAX_USER_REPLIES and budget.steps > 0 and used < allowance:
                    replies += 1
                    history[-1]['observation'] = {'user_reply': USER_REPLY[kind].format(message=query)}
                    continue
                return None, 'asked_user' if kind == 'ask_user' else 'asked_conflict', history
            history.append({'action': action, 'observation': {'error': f'{field} is required'}})
            continue
        if action.get('action') != 'finish':
            if action.get('action') == 'new_tag':
                history.append({'action': action, 'observation': {'error': 'Đã dùng hết số lần new_tag của ca này.'}})
                continue
            result = await policy.dispatch(action, lookup)
            history.append({'action': action, 'observation': result})
            continue
        plan = action.get('plan')
        passed, rank, feedback = await policy.verify_submission(store, state['trip'], plan)
        if best_rank is None or rank > best_rank:
            best_rank, best_plan = rank, plan
        history.append({'action': action, 'observation': feedback})
        if passed or checks >= revisions:
            return best_plan, 'submitted' if best_plan is not None else 'no_plan', history
        checks += 1
    return best_plan, 'step_limit', history
