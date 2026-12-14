"""Single source of truth for Constraint_DSL functions, values and prompt docs."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

COLLECTIONS: Final = ('sightseeing', 'meals', 'hotel', 'days')
ELEMENT_KINDS: Final = ('sightseeing', 'meals', 'hotel', 'place')
GLOBAL_VARS: Final = ('travelers', 'n_days', 'n_nights')
WEEKDAY_VALUES: Final = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
MEAL_VALUES: Final = ('breakfast', 'lunch', 'dinner')
COST_VALUES: Final = ('total', 'hotel', 'tickets', 'food', 'transport')
COLLECTION_VI: Final = {'sightseeing': 'điểm tham quan', 'meals': 'bữa ăn', 'hotel': 'khách sạn',
                        'days': 'các ngày'}


@dataclass(frozen=True)
class FunctionSpec:
    name: str
    group: str            # collection | element | day | global | aggregate | objective
    signature: str        # human-readable signature for docs
    applies_to: tuple     # element kinds accepted (element group) or collections (aggregate)
    returns: str
    description_vi: str
    render_vi: str        # fallback phrase used by the renderer


_SPECS = [
    FunctionSpec('day', 'collection', 'day(T, d)', ('sightseeing', 'meals'), 'collection',
                 'Phần tử của T trong ngày d (d là số ngày 1..n hoặc biến ngày)', 'các {0} của ngày {1}'),
    FunctionSpec('filter', 'collection', 'filter(T, cond)', COLLECTIONS, 'collection',
                 'Tập con của T gồm phần tử thỏa cond (gắn x, hoặc d khi T là days)', '{0} thỏa {1}'),
    FunctionSpec('union', 'collection', 'union(A, B)', COLLECTIONS, 'collection',
                 'Hợp hai tập cùng loại', 'hợp của {0} và {1}'),
    FunctionSpec('inter', 'collection', 'inter(A, B)', COLLECTIONS, 'collection',
                 'Giao hai tập cùng loại', 'giao của {0} và {1}'),
    FunctionSpec('diff', 'collection', 'diff(A, B)', COLLECTIONS, 'collection',
                 'Phần tử của A không có trong B', '{0} trừ {1}'),
    FunctionSpec('label', 'element', "label(x, 'q')", ('sightseeing', 'meals', 'hotel'), 'bool',
                 'Phần tử thuộc loại/đáp ứng nhãn q (do agent gán nhãn quyết định)', '{0} thuộc loại {1}'),
    FunctionSpec('name', 'element', 'name(x)', ELEMENT_KINDS, 'name',
                 "Tên POI; so sánh name(x) == 'Tên' để chỉ một địa điểm cụ thể", 'tên của {0}'),
    FunctionSpec('price', 'element', 'price(x)', ('sightseeing', 'meals', 'hotel'), 'num',
                 'Giá VND: vé mỗi người (tham quan), giá mỗi phần (bữa ăn), giá phòng mỗi đêm (khách sạn)', 'giá của {0}'),
    FunctionSpec('rating', 'element', 'rating(x)', ('sightseeing', 'meals', 'hotel'), 'num',
                 'Điểm đánh giá thang 0–5', 'điểm đánh giá của {0}'),
    FunctionSpec('star', 'element', 'star(x)', ('hotel',), 'num',
                 'Hạng sao khách sạn 1–5', 'hạng sao của {0}'),
    FunctionSpec('rooms', 'element', 'rooms(x)', ('hotel',), 'num',
                 'Số phòng đặt cho cả đoàn', 'số phòng của {0}'),
    FunctionSpec('meal', 'element', 'meal(x)', ('meals',), 'meal',
                 "Loại bữa: 'breakfast', 'lunch', 'dinner'", 'loại bữa của {0}'),
    FunctionSpec('start', 'element', 'start(x)', ('sightseeing', 'meals'), 'time',
                 "Giờ bắt đầu 'HH:MM'", 'giờ bắt đầu của {0}'),
    FunctionSpec('end', 'element', 'end(x)', ('sightseeing', 'meals'), 'time',
                 "Giờ kết thúc 'HH:MM'", 'giờ kết thúc của {0}'),
    FunctionSpec('duration', 'element', 'duration(x)', ('sightseeing', 'meals'), 'num',
                 'Thời lượng (phút)', 'thời lượng (phút) của {0}'),
    FunctionSpec('day_of', 'element', 'day_of(x)', ('sightseeing', 'meals'), 'num',
                 'Số thứ tự ngày của phần tử', 'ngày của {0}'),
    FunctionSpec('travel_to', 'element', 'travel_to(x)', ('sightseeing', 'meals'), 'num',
                 'Phút di chuyển từ điểm ngay trước tới x', 'phút di chuyển tới {0}'),
    FunctionSpec('dist_km', 'element', 'dist_km(a, b)', ELEMENT_KINDS, 'num',
                 'Khoảng cách đường chim bay (km)', 'khoảng cách (km) giữa {0} và {1}'),
    FunctionSpec('weekday', 'day', 'weekday(d)', (), 'weekday',
                 "Thứ của ngày: 'monday'..'sunday'", 'thứ của ngày {0}'),
    FunctionSpec('leave_time', 'day', 'leave_time(d)', (), 'time',
                 "Giờ rời khách sạn 'HH:MM'", 'giờ rời khách sạn ngày {0}'),
    FunctionSpec('return_time', 'day', 'return_time(d)', (), 'time',
                 "Giờ về khách sạn 'HH:MM'", 'giờ về khách sạn ngày {0}'),
    FunctionSpec('travel_minutes', 'day', 'travel_minutes(d)', (), 'num',
                 'Tổng phút di chuyển trong ngày', 'tổng phút di chuyển ngày {0}'),
    FunctionSpec('place', 'global', "place('tên')", (), 'elem:place',
                 'Một POI bất kỳ trong dữ liệu theo tên (không cần có trong lịch)', 'địa điểm {0}'),
    FunctionSpec('cost', 'global', "cost('total'|'hotel'|'tickets'|'food'|'transport')", (), 'num',
                 'Tổng tiền cả đoàn (VND) theo hạng mục', 'chi phí {0} của cả đoàn'),
    FunctionSpec('count', 'aggregate', 'count(T) | count(T, cond)', COLLECTIONS, 'num',
                 'Số phần tử (thỏa cond)', 'số {0}'),
    FunctionSpec('exists', 'aggregate', 'exists(T, cond)', COLLECTIONS, 'bool',
                 'Có ít nhất một phần tử thỏa cond', 'có {0} thỏa {1}'),
    FunctionSpec('all', 'aggregate', 'all(T, cond)', COLLECTIONS, 'bool',
                 'Mọi phần tử thỏa cond (tập rỗng: đúng)', 'mọi {0} thỏa {1}'),
    FunctionSpec('sum', 'aggregate', 'sum(T, num)', COLLECTIONS, 'num',
                 'Tổng giá trị số trên các phần tử', 'tổng {1} trên {0}'),
    FunctionSpec('min', 'aggregate', 'min(T, num)', COLLECTIONS, 'num',
                 'Giá trị nhỏ nhất', 'giá trị nhỏ nhất của {1} trên {0}'),
    FunctionSpec('max', 'aggregate', 'max(T, num)', COLLECTIONS, 'num',
                 'Giá trị lớn nhất', 'giá trị lớn nhất của {1} trên {0}'),
    FunctionSpec('one', 'aggregate', 'one(T, cond)', ('sightseeing', 'meals', 'hotel'), 'element',
                 'Phần tử duy nhất thỏa cond (khớp khác 1 phần tử thì điều kiện không đạt)', '{0} duy nhất thỏa {1}'),
    FunctionSpec('maximize', 'objective', 'maximize(num)', (), 'objective',
                 'Sở thích: càng lớn càng tốt (chỉ dùng ở gốc Preference)', 'ưu tiên giá trị lớn của {0}'),
    FunctionSpec('minimize', 'objective', 'minimize(num)', (), 'objective',
                 'Sở thích: càng nhỏ càng tốt (chỉ dùng ở gốc Preference)', 'ưu tiên giá trị nhỏ của {0}'),
]

REGISTRY: Final = {s.name: s for s in _SPECS}
AGGREGATES: Final = frozenset(n for n, s in REGISTRY.items() if s.group == 'aggregate')
BINDERS: Final = AGGREGATES | {'filter'}
OBJECTIVES: Final = frozenset({'maximize', 'minimize'})
RESERVED_NAMES: Final = frozenset(COLLECTIONS) | frozenset(REGISTRY) | frozenset(GLOBAL_VARS) | {'x', 'd', 'True', 'False'}

MAX_LENGTH: Final = 500
MAX_DEPTH: Final = 12
MAX_PROGRAM_LENGTH: Final = 2000
MAX_STATEMENTS: Final = 40
MAX_BLOCK_DEPTH: Final = 12

EXAMPLES_CONSTRAINT: Final = [
    ("ít nhất 5 điểm tham quan", "count(sightseeing) >= 5"),
    ("đúng 5 điểm tham quan", "count(sightseeing) == 5"),
    ("tối đa 6 điểm cả chuyến", "count(sightseeing) <= 6"),
    ("đúng 2 bảo tàng", "count(sightseeing, label(x, 'bảo tàng')) == 2"),
    ("phải có công viên nước", "count(sightseeing, label(x, 'công viên nước')) >= 1"),
    ("phải đi Dinh Độc Lập", "exists(sightseeing, name(x) == 'Dinh Độc Lập')"),
    ("đừng xếp chùa", "count(sightseeing, label(x, 'chùa')) == 0"),
    ("mỗi ngày tối đa 3 điểm", "all(days, count(day(sightseeing, d)) <= 3)"),
    ("có cả món nước và món khô", "exists(meals, label(x, 'món nước')) and exists(meals, label(x, 'món khô'))"),
    ("mỗi phần ăn không quá 100k", "all(meals, price(x) <= 100000)"),
    ("ngân sách 6 triệu", "cost('total') <= 6000000"),
    ("trung bình mỗi người tiền ăn không quá 500k", "cost('food') / travelers <= 500000"),
    ("khách sạn 4 sao", "all(hotel, star(x) >= 4)"),
    ("khách sạn phải có hồ bơi", "all(hotel, label(x, 'có hồ bơi'))"),
    ("khách sạn gần chợ Bến Thành (1 km)", "all(hotel, dist_km(x, place('Chợ Bến Thành')) <= 1)"),
    ("ngày 1 về khách sạn trước 18h", "return_time(1) <= '18:00'"),
    ("bảo tàng xếp buổi sáng", "all(filter(sightseeing, label(x, 'bảo tàng')), start(x) < '12:00')"),
]
EXAMPLES_PREFERENCE: Final = [
    ("thích bảo tàng", "maximize(count(sightseeing, label(x, 'bảo tàng')))"),
    ("thích món Việt", "maximize(count(meals, label(x, 'món Việt')))"),
    ("khách sạn có hồ bơi thì tốt", "maximize(count(hotel, label(x, 'có hồ bơi')))"),
    ("muốn đi các điểm nổi tiếng", "maximize(count(sightseeing, label(x, 'nổi tiếng')))"),
    ("ít di chuyển", "minimize(sum(days, travel_minutes(d)))"),
]
EXAMPLE_PROGRAM: Final = (
    "nếu có đi Đầm Sen thì ngày đó không xếp thêm điểm nào khác",
    "for day_i in days:\n"
    "    if exists(day(sightseeing, day_i), name(x) == 'Đầm Sen'):\n"
    "        if count(day(sightseeing, day_i)) > 1:\n"
    "            return False\n"
    "return True")


def render_prompt_docs() -> str:
    rows = ['| Hàm | Áp dụng | Trả về | Ý nghĩa |', '|---|---|---|---|']
    for s in _SPECS:
        rows.append(f"| `{s.signature}` | {', '.join(s.applies_to) or '—'} | {s.returns} | {s.description_vi} |")
    lines = [
        '## Constraint_DSL',
        'Ràng buộc và sở thích viết bằng một ngôn ngữ con dạng Python (theo DSL của ChinaTravel).',
        f"Tập hợp: {', '.join('`'+c+'`' for c in COLLECTIONS)}. Biến chuyến đi: "
        f"{', '.join('`'+v+'`' for v in GLOBAL_VARS)}.",
        'Hàm tổng hợp (count, exists, all, sum, min, max, one) và filter gắn biến `x` cho phần tử; '
        'khi tập là `days` thì gắn biến `d`.',
        '', *rows, '',
        'Toán tử: `and`, `or`, `not`, so sánh một toán tử (`==`, `!=`, `<`, `<=`, `>`, `>=`), '
        '`+`, `-`, `*`, `/`, `a if cond else b`. Hằng: số, chuỗi trong nháy đơn, `True`, `False`.',
        f"Giá trị hợp lệ: thứ {list(WEEKDAY_VALUES)}; bữa {list(MEAL_VALUES)}; cost {list(COST_VALUES)}; giờ dạng 'HH:MM'.",
        '',
        '### Hai dạng',
        f'1. Dạng biểu thức (ưu tiên, tối đa {MAX_LENGTH} ký tự): một biểu thức duy nhất.',
        f'2. Dạng chương trình (chỉ khi cần biến trung gian, vòng lặp hoặc rẽ nhánh; tối đa {MAX_PROGRAM_LENGTH} ký tự, '
        f'{MAX_STATEMENTS} câu lệnh): các câu lệnh `v = e`, `v += e` (`-=`, `*=`, `/=`), `for v in T:`, '
        '`if c:`/`elif c:`/`else:`, `return e`; thụt lề 4 dấu cách; câu cuối phải là `return`. '
        'Biến phải được gán trước khi dùng; không đặt tên biến trùng tên tập hợp, hàm, biến chuyến đi, `x`, `d`.',
        'Ràng buộc trả về bool. Sở thích là `maximize(num)` hoặc `minimize(num)` (dạng chương trình: `return maximize(...)`).',
        'Không dùng: thuộc tính (a.b), chỉ mục (a[i]), list/dict/tuple, lambda, while, def, import, `in`, `is`, so sánh nối chuỗi.',
        '',
        '### Ví dụ ràng buộc',
        *[f'- "{t}" → `{e}`' for t, e in EXAMPLES_CONSTRAINT],
        '### Ví dụ sở thích',
        *[f'- "{t}" → `{e}`' for t, e in EXAMPLES_PREFERENCE],
        '### Ví dụ dạng chương trình',
        f'"{EXAMPLE_PROGRAM[0]}" →', '```', EXAMPLE_PROGRAM[1], '```',
    ]
    return '\n'.join(lines)
