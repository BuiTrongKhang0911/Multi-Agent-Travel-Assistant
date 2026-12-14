"""Copy factual POI details into Markdown; never generate missing facts/URLs."""

import re
from urllib.parse import urlsplit, quote

DAYS=['monday','tuesday','wednesday','thursday','friday','saturday','sunday']
VI=['Thứ Hai','Thứ Ba','Thứ Tư','Thứ Năm','Thứ Sáu','Thứ Bảy','Chủ nhật']


def text(value):
    return re.sub(r'([\\`*{}\[\]<>#|])',r'\\\1',str(value)).replace('\n',' ')


def url(value):
    if not isinstance(value,str):return None
    value=value.strip()
    try:
        parsed=urlsplit(value)
        if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username or parsed.password:return None
    except ValueError:return None
    return quote(value,safe=':/?&=%+#@!$,;~-._')


def maps_url(value):
    parsed=urlsplit(value);host=(parsed.hostname or '').lower()
    return host in {'maps.google.com','maps.app.goo.gl'} or (host in {'google.com','www.google.com','goo.gl'} and parsed.path.startswith('/maps'))


def number(value):
    if isinstance(value,bool) or not isinstance(value,(float,int)):return None
    return f'{value:,.0f}' if float(value).is_integer() else str(value)


def details(p,vi):
    out=[]
    labels=('Địa chỉ','Giá tham khảo','Giờ mở cửa tham khảo','Đánh giá','Điện thoại','Website chính thức') if vi else ('Address','Reference prices','Reference hours','Ratings','Phone','Official website')
    address=p.get('address') or p.get('street_address')
    if address:out.append(f'- **{labels[0]}:** {text(address)}')
    costs=[]
    for c in p.get('costs') or []:
        span=c.get('range') or {};amount=number(c.get('amount'))
        if amount is None:
            low,high=number(span.get('min_amount')),number(span.get('max_amount'))
            amount=f'{low}–{high}' if low is not None and high is not None else None
        desc=c.get('description')
        if amount is not None or desc:
            costs.append((text(desc)+' — ' if desc else '')+(amount+' '+text(c.get('currency_code') or '') if amount is not None else ''))
    if costs:out.append(f'- **{labels[1]}:** '+'; '.join(costs))
    periods=(p.get('opening_hours') or {}).get('weekly_periods') or []
    groups={}
    for day in DAYS:
        intervals=[]
        for row in periods:
            if row.get('day_of_week')!=day:continue
            a,b=row.get('opens_at'),row.get('closes_at')
            if a and b:
                overnight=b<a
                intervals.append(f'{text(a)}–{text(b)}'+((' (ngày kế tiếp)' if vi else ' (next day)') if overnight else ''))
        if intervals:groups.setdefault(', '.join(intervals),[]).append(VI[DAYS.index(day)] if vi else day.title())
    if groups:out.append(f'- **{labels[2]}:** '+'; '.join(', '.join(days)+': '+hours for hours,days in groups.items()))
    ratings=[]
    for r in p.get('rating') or []:
        score,scale=r.get('score'),r.get('scale')
        if not isinstance(score,(float,int)) or not isinstance(scale,(float,int)) or scale<=0:continue
        value=f'{text(r.get("source") or "")}: {score}/{scale}'
        count=r.get('review_count')
        if isinstance(count,int) and not isinstance(count,bool):value+=f' ({count:,} '+('đánh giá)' if vi else 'reviews)')
        ratings.append(value)
    if ratings:out.append(f'- **{labels[3]}:** '+'; '.join(ratings))
    if p.get('phone'):out.append(f'- **{labels[4]}:** {text(p["phone"])}')
    website=url(p.get('official_website'))
    if website:out.append(f'- **{labels[5]}:** [Website]({website})')
    return out
