"""Deterministic VND price and weekly opening checks; missing facts stay unknown."""
from travel_agent.poi_identity import poi_identity

from datetime import datetime, timezone, timedelta
from decimal import Decimal
import math
from zoneinfo import ZoneInfo

DAYS = ['monday','tuesday','wednesday','thursday','friday','saturday','sunday']
PERIODS = {'morning': (360,660), 'noon': (660,900),
           'afternoon': (900,1080), 'evening': (1080,1440)}


def price_cap(amount):
    value=Decimal(str(amount))
    if value == 0:
        return 0  # Free is an explicit zero, not a 200k allowance.
    if value < 200000:
        return 200000
    factor=Decimal('1.5') if value < 500000 else Decimal('1.3') if value < 3000000 else Decimal('1.1')
    return int(value*factor)


def numeric(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>=0


def cost_bounds(cost):
    """Expand only a single stated amount or the range's upper bound."""
    if cost.exact_amount is not None:
        return 0, price_cap(cost.exact_amount)
    return (cost.min_amount if cost.min_amount is not None else 0,
            price_cap(cost.max_amount) if cost.max_amount is not None else math.inf)


def check_cost(poi, cost):
    if cost is None:
        return 'not_requested'
    lower,upper=cost_bounds(cost)
    known=False
    for item in poi.get('costs',[]):
        if item.get('type') != cost.type or item.get('currency_code') != 'VND':
            continue
        amount=item.get('amount')
        span=item.get('range') or {}
        lo,hi=(amount,amount) if numeric(amount) else (span.get('min_amount'),span.get('max_amount'))
        if not numeric(lo) or not numeric(hi) or lo>hi:
            continue
        known=True
        if max(lower,lo)<=min(upper,hi):
            return 'pass'
    return 'fail' if known else 'unknown'


def minutes(value):
    if value=='24:00':return 1440
    h,m=map(int,value.split(':'))
    if not 0<=h<24 or not 0<=m<60:raise ValueError('Invalid clock')
    return h*60+m


def application_now(context):
    tz_name=context.get('timezone') or 'Asia/Saigon'
    try:tz=ZoneInfo(tz_name)
    except Exception:
        if tz_name not in {'Asia/Saigon','Asia/Ho_Chi_Minh'}:raise ValueError('Unknown timezone')
        tz=timezone(timedelta(hours=7))
    supplied=context.get('current_time')
    if supplied:
        now=datetime.fromisoformat(supplied.replace('Z','+00:00'))
        if now.tzinfo is None:raise ValueError('current_time must include UTC offset')
        return now.astimezone(tz)
    return datetime.now(tz)


def opening_intervals(poi, day):
    """Anchor offsets to the requested start weekday, including next-day hours.

    Friday 21:00..Saturday 00:30 may be covered by one overnight Friday
    period or contiguous Friday/Saturday periods; a gap at midnight fails.
    """
    periods=(poi.get('opening_hours') or {}).get('weekly_periods',[])
    if not periods:return None
    intervals=[]
    valid=False
    for item in periods:
        try:
            index=DAYS.index(item['day_of_week'])
            start,end=minutes(item['opens_at']),minutes(item['closes_at'])
        except (KeyError,ValueError,TypeError):continue
        valid=True
        if start==0 and end==1439:end=1440  # Existing DB 24/7 convention.
        if end<=start:end+=1440
        for offset in [-1,0,1]:
            if index==(day+offset)%7:
                intervals.append((offset*1440+start,offset*1440+end))
    if not valid:return None
    merged=[]
    for start,end in sorted(intervals):
        if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else:merged.append((start,end))
    return merged


def check_time(poi, condition, now):
    if condition is None:return 'not_requested'
    day=DAYS.index(condition.day_of_week) if condition.day_of_week else now.weekday()
    spans=opening_intervals(poi,day)
    if spans is None:return 'unknown'
    if condition.mode=='now':
        point=now.hour*60+now.minute
        ok=any(a<=point<b for a,b in spans)
    elif condition.mode=='at_time':
        point=minutes(condition.start_time)
        ok=any(a<=point<b for a,b in spans)
    elif condition.mode in {'day_period','after_time'}:
        start,end=PERIODS[condition.period] if condition.mode=='day_period' else (minutes(condition.start_time),1440)
        ok=any(max(a,start)<min(b,end) for a,b in spans)
    else:
        start,end=(0,1440) if condition.mode=='open_24h' else (minutes(condition.start_time),minutes(condition.end_time))
        if end<start:end+=1440
        ok=any(a<=start and b>=end for a,b in spans)
    return 'pass' if ok else 'fail'


def filter_constraints(records, plan, context=None):
    context=context or {}
    now=application_now(context) if plan.time else None
    checks={}
    kept=[]
    for record in records:
        poi=record.get('poi',record)
        checks[poi_identity(poi)]={'time':check_time(poi,plan.time,now),'cost':check_cost(poi,plan.cost)}
        if all(v in {'pass','not_requested'} for v in checks[poi_identity(poi)].values()):kept.append(record)
    unknown=sum('unknown' in x.values() for x in checks.values())
    limitations=[]
    if unknown:limitations.append(f'{unknown} POI thiếu dữ liệu giờ/giá để xác nhận điều kiện; không đưa vào pool đã lọc.')
    if plan.cost:
        limitations.append('Giá lọc là khoảng truy xuất đã nới, có thể là giá món/giá khởi điểm/giá lịch sử; không bảo đảm tổng chi hoặc giá hiện tại.')
    return kept,{'checks':checks,'input_count':len(records),'output_count':len(kept),
                 'current_time':now.isoformat() if now else None,
                 'cost_original':plan.cost.model_dump() if plan.cost else None,
                 'cost_search_max_vnd':(None if math.isinf(cost_bounds(plan.cost)[1]) else cost_bounds(plan.cost)[1]) if plan.cost else None,
                 'period_windows_minutes':PERIODS,'limitations':limitations}
