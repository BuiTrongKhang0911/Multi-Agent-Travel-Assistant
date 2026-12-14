"""Typed requirement templates. Each template compiles exactly into solver constraints and is checked by the
verifier on the final plan. The prompt documentation is generated from TEMPLATES, so this file is the single
source of truth for what the planner may write.

Common building blocks used inside params:
  target  : 'sight' | 'meal' | 'hotel'
  filter  : {"tags": [sight or hotel tags], "dishes": [dish tags or dish groups], "names": [place names],
             "zones": [ticket zones the chosen ticket must include: "khu_nuoc" | "khu_kho"],
             "new_tags": [{"key": snake_case, "vi": [synonyms], "definition": "one sentence"}],
             "area": {"level": "district" | "ward", "name": "administrative area as requested"}}
             An item matches when it matches ANY listed tag/dish/name (OR) AND its chosen ticket covers every
             zone in `zones`. When present, `area` always requires the POI to lie in that polygon.
             Empty filter = every item. match "all" requires every criterion on the same POI; default "any".
  scope   : {"days": [1, 2] or null (whole trip), "meals": ["breakfast"|"lunch"|"dinner"] or null,
             "per_day": false}   per_day=true applies a count to EACH day in `days` (or every day).
"""
from __future__ import annotations

TARGETS = ('sight', 'meal', 'hotel')
OPS = ('>=', '<=', '==')
MEAL_KINDS = ('breakfast', 'lunch', 'dinner')
BUDGET_CATEGORIES = ('total', 'hotel', 'tickets', 'food', 'transport')
PRICE_UNITS = ('person', 'dish', 'night_room', 'night_group')
METRICS = ('cost', 'travel_minutes', 'visits', 'waiting', 'walking')

TEMPLATES = {
    'count': {
        'doc': 'Number of items of `target` matching `filter` inside `scope` compared with k. '
               '"ít nhất 5 điểm" -> target sight, op >=, k 5. "đúng 2 chùa" -> filter tags [chua], op ==, k 2. '
               '"mỗi ngày 1 bảo tàng" -> scope per_day true, op >=, k 1. "có công viên nước" -> op >=, k 1.',
        'params': {'target': TARGETS, 'filter': 'filter', 'scope': 'scope', 'op': OPS, 'k': 'int'},
    },
    'only': {
        'doc': 'Every item of `target` inside `scope` must match `filter`. "chỉ đi chùa" -> target sight, filter '
               'tags [chua]. "tối ngày 2 chỉ ăn phở" -> target meal, scope days [2], meals [dinner], dishes [phở]. '
               'Combine with a count template when the user also needs the item to exist.',
        'params': {'target': TARGETS, 'filter': 'filter', 'scope': 'scope'},
    },
    'avoid': {
        'doc': 'No item of `target` inside `scope` may match `filter`, except places listed in `except_names`. '
               '"đừng xếp chùa" -> filter tags [chua]. "không chợ nào trừ Chợ Bình Tây" -> filter tags [cho], '
               'except_names [key for Chợ Bình Tây]. "đừng ăn bún bò" -> target meal, dishes [bún bò]. '
               '"không chơi khu nước" -> target sight, filter zones ["khu_nuoc"] (the park stays allowed '
               'with a ticket that excludes the water zone).',
        'params': {'target': TARGETS, 'filter': 'filter', 'scope': 'scope', 'except_names': 'names'},
    },
    'visit': {
        'doc': 'A named place must be visited (sight) or eaten at (meal) or stayed at (hotel). Optional day, '
               'meal, earliest start, latest end, min/max minutes on site. "ngày 1 phải ghé Dinh Độc Lập từ 10h" '
               '-> name = key for Dinh Độc Lập, day 1, start_after "10:00". Ticket zones of a park go to zones/forbid_zones, never '
               'into the name: "Đầm Sen khô" / "công viên văn hóa Đầm Sen" -> use the key for Đầm Sen, zones ["khu_kho"], '
               'forbid_zones ["khu_nuoc"]; "chơi cả khu nước và khu khô Đầm Sen" -> zones ["khu_nuoc", "khu_kho"].',
        'params': {'target': TARGETS, 'name': 'name', 'day': 'int?', 'meal': 'meal?', 'start_after': 'clock?',
                   'end_before': 'clock?', 'min_minutes': 'int?', 'max_minutes': 'int?',
                   'zones': 'zones?', 'forbid_zones': 'zones?'},
    },
    'timing': {
        'doc': 'Time rule for items matching `filter` in `scope`: start_after / end_before / min_minutes / '
               'max_minutes. "bảo tàng ở tối đa 90 phút" -> filter tags [bao_tang], max_minutes 90.',
        'params': {'target': ('sight', 'meal'), 'filter': 'filter', 'scope': 'scope', 'start_after': 'clock?',
                   'end_before': 'clock?', 'min_minutes': 'int?', 'max_minutes': 'int?'},
    },
    'price_cap': {
        'doc': 'Each item costs at most `amount` VND per `unit`. "ăn không quá 100k/phần" -> target meal, '
               'unit dish. "100k/người mỗi bữa" -> unit person. "vé mỗi điểm dưới 200k" -> target sight, unit '
               'person. "phòng dưới 1 triệu/đêm" -> target hotel, unit night_room.',
        'params': {'target': TARGETS, 'unit': PRICE_UNITS, 'amount': 'number', 'filter': 'filter?', 'scope': 'scope?'},
    },
    'budget': {
        'doc': 'Total spending of the whole group for a category is at most `amount` VND. '
               '"ngân sách 6 triệu" -> category total. "tiền khách sạn dưới 2 triệu" -> category hotel.',
        'params': {'category': BUDGET_CATEGORIES, 'amount': 'number'},
    },
    'hotel_star': {
        'doc': 'Hotel star class. "khách sạn 4 sao" means exactly 4 -> min 4, max 4. Only "từ 4 sao trở lên" / '
               '"ít nhất 4 sao" -> min 4, max null.',
        'params': {'min': 'int?', 'max': 'int?'},
    },
    'hotel_has': {
        'doc': 'Hotel must offer every tag in `tags` (hotel tags, e.g. ho_boi, bua_sang, ban_cong).',
        'params': {'tags': 'hotel_tags'},
    },
    'near': {
        'doc': 'Items of `target` matching `filter` must be within `km` (straight line) of a named place or of '
               'the hotel. "khách sạn gần chợ Bến Thành" -> target hotel, place = key for Chợ Bến Thành, km 1.5. '
               '"quán ăn gần khách sạn" -> target meal, place "hotel", km 2.',
        'params': {'target': TARGETS, 'place': 'name_or_hotel', 'km': 'number', 'filter': 'filter?', 'scope': 'scope?'},
    },
    'day_window': {
        'doc': 'Departure and return times on the given days (all days when days is null): leave the hotel no '
               'earlier than `leave_after`, no later than `leave_before`, and be back by `return_before`. '
               '"đừng đi trước 8 giờ" -> leave_after "08:00". "muộn nhất 9 giờ rưỡi phải rời khách sạn" / "lên '
               'đường trễ nhất 9h30" -> leave_before "09:30". "về trước 21h" -> return_before "21:00". Use core.day_start/day_end '
               'for "mỗi ngày đi 8h về 20h".',
        'params': {'days': 'days?', 'leave_after': 'clock?', 'leave_before': 'clock?', 'return_before': 'clock?'},
    },
    'order': {
        'doc': 'Place `first` is visited before place `second` (same or earlier day).',
        'params': {'first': 'name', 'second': 'name'},
    },
    'travel_limit': {
        'doc': 'Driving limit: per leg (`per_leg_minutes`) and/or per day (`per_day_minutes`).',
        'params': {'per_leg_minutes': 'int?', 'per_day_minutes': 'int?'},
    },
    'meal_slot': {
        'doc': 'The given meal must be scheduled on the given days. "ngày 2 phải ăn tối" -> days [2], meal dinner. '
               'Use together with `only` for "tối ngày 2 phải ăn phở".',
        'params': {'days': 'days?', 'meal': MEAL_KINDS},
    },
    'prefer': {
        'doc': 'Not used for user requests (every request is hard: write "thích bảo tàng" as count >= 1). '
               'Kept for internal tie-breaking only.',
        'params': {'target': TARGETS, 'filter': 'filter', 'scope': 'scope?'},
    },
    'custom': {
        'doc': 'LAST RESORT, only when no template above can express the request. params.expr is ONE boolean '
               'expression in the DSL below; it is checked on the finished plan (the solver retries if it fails). '
               'Collections: sightseeing, meals, hotel, days. Functions: count(T[, cond]), exists(T, cond), '
               'all(T, cond), sum(T, num), min/max(T, num), filter(T, cond), day(T, d), label(x, \'tag\'), '
               'name(x) == \'Tên\', price(x), rating(x), star(x), meal(x), start(x), end(x), duration(x), '
               'travel_to(x), day_of(x), weekday(d), leave_time(d), return_time(d), travel_minutes(d), '
               'cost(\'total\'|\'hotel\'|\'tickets\'|\'food\'|\'transport\'), dist_km(a, b), place(\'Tên\'). '
               'Example "ngày nào về muộn hơn 20h thì hôm đó không quá 3 điểm": '
               'all(days, return_time(d) <= \'20:00\' or count(day(sightseeing, d)) <= 3).',
        'params': {'expr': 'dsl'},
    },
    'optimize': {
        'doc': 'SOFT only. minimize or maximize a metric: cost, travel_minutes, visits, waiting, walking. '
               '"càng rẻ càng tốt" -> minimize cost. "đi được nhiều chỗ" -> maximize visits.',
        'params': {'direction': ('minimize', 'maximize'), 'metric': METRICS},
    },
}

HARD_ONLY = {'budget', 'hotel_star', 'day_window'}
SOFT_ONLY = {'prefer', 'optimize'}


def prompt_doc():
    lines = []
    for name, spec in TEMPLATES.items():
        params = ', '.join(f'{k}: {v if isinstance(v, str) else "|".join(v)}' for k, v in spec['params'].items())
        lines.append(f'- {name}({params})\n  {spec["doc"]}')
    return '\n'.join(lines)
