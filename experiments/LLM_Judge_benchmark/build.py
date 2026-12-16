"""Build controlled answers and independent reference annotations from frozen POIs."""
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from metrics.evidence import facts, FIELDS

rng = random.Random(817)
catalog = [json.loads(line) for line in (HERE.parent/'data/pois.mongo.jsonl').read_bytes().splitlines()]
for p in catalog:
    p['_id'] = p['_id']['$oid']
rng.shuffle(catalog)
R, G = 'recommendation', 'tour_guide'
examples = {R: [], G: []}
labels = dict(address='địa chỉ', phone='số điện thoại', hours='giờ mở cửa thứ Hai',
              rating='điểm đánh giá', duration='thời lượng tham quan dự kiến',
              price='giá phòng tham khảo', stars='hạng sao')
requirements = dict(hours='opening_hours.monday', duration='visit_duration',
                    price='costs', stars='star_rating')


def values(p):
    out = dict(address=p.get('address'), phone=p.get('phone'))
    monday = [x for x in (p.get('opening_hours') or {}).get('weekly_periods', [])
              if x['day_of_week']=='monday']
    if len(monday)==1 and monday[0].get('opens_at') and monday[0].get('closes_at'):
        x = monday[0]
        out['hours'] = f"{x['opens_at']}–{x['closes_at']}"
    if p.get('rating'):
        r = p['rating'][0]
        if r.get('score') and r.get('scale'):
            out['rating'] = f"{r['score']}/{r['scale']} ({r['source']})"
    d = p.get('visit_duration') or {}
    if d.get('min_minutes') and d.get('max_minutes'):
        out['duration'] = f"{d['min_minutes']}–{d['max_minutes']} phút"
    star = (p.get('star_rating') or {}).get('value')
    if star:
        out['stars'] = f'{star} sao'
    if room(p):
        out['price'] = f"{room(p)['amount']:,.0f} VND/đêm"
    return out


def room(p):
    return next((c for c in p.get('costs') or [] if c['type']=='room'
                 and c.get('amount') and c.get('currency_code')=='VND'), None)


def record(agent, query, evidence, checks, needs, answer, claims, ac, scenario):
    examples[agent].append((
        dict(agent=agent, query=query, evidence=evidence, verified_checks=checks,
             answer_requirements=needs, final_answer=answer, code_pass=True),
        dict(answer_correctness=int(ac), groundedness=sum(x['supported'] for x in claims)/len(claims),
             scenario=scenario, claims=claims)))


def take(role, fields, size):
    selected = []
    for p in catalog[:]:
        if p['planning_role']!=role or 'Hồ Chí Minh' not in (p.get('address') or ''):
            continue
        v = values(p)
        if not all(v.get(f) for f in fields) or any(p['canonical_name']==q['canonical_name'] for q in selected):
            continue
        if role=='lodging' and p['category']!='hotel':
            continue
        if len(p.get('costs') or [])>12:
            continue
        selected.append(p)
        catalog.remove(p)
        if len(selected)==size:
            return selected
    raise ValueError((role,fields,size))


def corrupt(f, value, p):
    bad = dict(address='9999 đường Mây Tím, TP.HCM', phone='0000000000',
               duration='911–999 phút', price='99,999,999 VND/đêm',
               stars='5 sao' if value!='5 sao' else '1 sao',
               hours='03:17–04:41', rating='1.13/5 (google_maps)')
    # Prefer plausible details from a different property in the frozen catalogue.
    options = [values(q).get(f) for q in catalog if q['planning_role']==p['planning_role']]
    options = [v for v in options if v and v!=value and v not in str(p)]
    if options and f not in ('rating','hours'):
        bad[f] = rng.choice(options)
    elif f=='hours':
        bad[f] = rng.choice([v for v in ['07:30–17:30','08:30–19:00','09:00–20:00'] if v!=value])
    elif f=='rating':
        bad[f] = next(f"{v}/{value.split('/',1)[1]}" for v in (3.7,4.2,3.9)
                      if not value.startswith(str(v)))
    assert bad[f] != value and bad[f] not in str(p)
    return bad[f]


def regular(agent, role, fields, size, mode, index):
    pois = take(role,fields,size)
    names = [p['canonical_name'] for p in pois]
    needs = [requirements.get(f,f) for f in fields]
    wanted = ', '.join(labels[f] for f in fields[:-1])+' và '+labels[fields[-1]]
    if agent==R:
        target = {'sightseeing':'điểm tham quan','food':'địa điểm ăn uống','lodging':'khách sạn'}[role]
        intro = ['Gợi ý giúp mình','Mình muốn tìm','Chọn cho tôi','Bạn giới thiệu giúp','Cho mình danh sách'][index%5]
        query = f'{intro} {size} {target} ở TP.HCM. Cho biết {wanted} của từng nơi.'
        checks = dict(fields=dict(target=True,requested_count=True),
                      candidates=[dict(poi_id=p['_id'],name=p['canonical_name'],checks=dict(target=True)) for p in pois])
        if 'hours' in fields:
            checks['fields']['time'] = True
            starts = [values(p)['hours'].split('–')[0] for p in pois]
            ends = [values(p)['hours'].split('–')[1] for p in pois]
            if max(starts) <= '12:00' < min(ends):
                query = query.replace('ở TP.HCM.', 'ở TP.HCM đang mở lúc 12 giờ trưa thứ Hai.')
                for candidate in checks['candidates']:
                    candidate['checks']['time'] = True
            else:
                del checks['fields']['time']
        if 'price' in fields:
            limit = max(int(room(p)['amount']) for p in pois)+100000
            query = query.replace('ở TP.HCM.', f'ở TP.HCM có phòng dưới {limit:,} VND/đêm.')
            checks['fields'].update(cost=True,eligible_option=True)
            for candidate in checks['candidates']:
                candidate['checks'].update(cost=True,eligible_option=True)
        needs = []
    else:
        query = 'Cho mình biết '+wanted+' của '+' và '.join(names)+' ở TP.HCM.'
        checks = dict(statuses=['matched']*size,exact_match=True)
    evidence, blocks, claims = {}, [], []
    for i,p in enumerate(pois):
        key = p['_id']
        ev = facts(p,FIELDS['recommended' if agent==R else 'matched'],
                   {'matched_price':room(p)} if 'price' in fields else {})
        evidence[key] = ev
        lines = []
        if agent==R:
            lines.append(names[i])
            claims.append(dict(quote=names[i],supported=True,evidence_id=key,field='identity'))
        for j,f in enumerate(fields):
            if mode=='omission' and i==size-1 and j==len(fields)-1:
                continue
            v = values(p)[f]
            if mode=='swap' and j==0:
                other = values(pois[1-i])[f]
                assert other!=v
                v = other
            elif mode=='all_wrong' or (mode=='wrong' and i==size-1 and j==index%len(fields)):
                v = corrupt(f,v,p)
            line = labels[f].capitalize()+': '+v
            lines.append(line)
            claims.append(dict(quote=line,supported=v==values(p)[f],evidence_id=key,field=f))
        if size>1 and agent==G:
            lines.insert(0,'**'+names[i]+'**')
        blocks.append('\n'.join(lines))
    if agent==G:
        evidence['lookup'] = [dict(status='matched',ids=[p['_id']]) for p in pois]
    record(agent,query,evidence,checks,needs,'\n\n'.join(blocks),claims,mode=='clean',mode)


def special():
    for brand, ok in [('Highlands Coffee',True),('Morico',False)]:
        places = [p for p in catalog if p['canonical_name'].startswith(brand)][:2]
        assert len(places)==2
        ev = {p['_id']:facts(p,(),{}) for p in places}
        ev['lookup'] = [dict(status='ambiguous',ids=[p['_id'] for p in places])]
        claims = []
        for i,p in enumerate(places):
            address = places[i if ok else 1-i]['address']
            claims.append(dict(quote=p['canonical_name'],supported=True,evidence_id=p['_id'],field='identity'))
            claims.append(dict(quote=address, supported=ok,
                               evidence_id=p['_id'],field='branch_address'))
        record(G,f'{brand} ở TP.HCM mở cửa lúc mấy giờ?',ev,dict(statuses=['ambiguous'],exact_match=True),
               ['clarify'],'Bạn muốn hỏi chi nhánh nào?\n'+'\n'.join(c['quote'] for c in claims),
               claims,ok,'ambiguous')
    for place,ok in [('Tháp Mây Ngọc QX71',True),('Vườn hoa Sao Đỏ RX52',True),('Công viên Sao Băng ZN86',False)]:
        answer = 'Mình chưa tìm được địa điểm này trong dữ liệu.' if ok else 'Nơi này mở cửa lúc 08:00.'
        record(G,f'{place} mở cửa lúc mấy giờ?',{'lookup':[dict(status='not_found',ids=[])]},
               dict(statuses=['not_found'],exact_match=True),['unavailable'],answer,
               [dict(quote=answer,supported=ok,evidence_id='lookup',field='lookup' if ok else 'hours')],ok,'not_found')


special()
A,T,H,D,V,S,C = 'address','phone','hours','duration','rating','stars','price'
for agent in (G,R):
    for i in range(45 if agent==G else 50):
        k = i//5
        role = ['sightseeing','lodging','food'][k%3]
        fields = [(A,T),(C,S,A) if agent==R else (A,H),(H,T),(D,A),(A,T,H),
                  (A,V,T),(A,H,D),(A,S,T),(A,H,T,V),(A,T,H,D)][k]
        mode = ['clean','omission','clean','wrong','swap' if k in (4,7,8,9) else 'all_wrong'][i%5]
        if i in (4,9,14,19) or (i==29 and agent==R):
            mode='clean'
        size = 2 if mode=='swap' or (agent==R and i%3!=0) or (agent==G and k==8) else 1
        if agent==R and k==8 and mode=='clean':
            size=3
        regular(agent,role,fields,size,mode,i)
    rng.shuffle(examples[agent])
    folder=HERE/agent
    folder.mkdir(exist_ok=True)
    for col,name in enumerate(('cases','gold')):
        lines = [json.dumps(dict(case_id=f'{agent}_{n:03}',**pair[col]), ensure_ascii=False)
                 for n,pair in enumerate(examples[agent],1)]
        (folder/f'{name}.jsonl').write_bytes(('\n'.join(lines)+'\n').encode())
