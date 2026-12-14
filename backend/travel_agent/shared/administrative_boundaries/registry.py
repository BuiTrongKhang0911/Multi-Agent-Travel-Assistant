"""Offline administrative polygon lookup and point-in-polygon filtering.

The local JSONL is the only boundary source at runtime. Named wards default
to the post-2025 units; an explicit legacy ward is never mapped to a larger
new ward. Coordinate order in GeoJSON is longitude, latitude.
"""
import hashlib
import json
import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from travel_agent.paths import HCM_BOUNDARIES

BOUNDARY_PATH = HCM_BOUNDARIES
HCM_ALIASES={'ho chi minh city','ho chi minh','thanh pho ho chi minh','tp hcm','tphcm','hcm','sai gon','saigon'}
DISTRICT_NUMBERS = {
    'mot': 1, 'nhat': 1, 'hai': 2, 'nhi': 2, 'ba': 3, 'tu': 4, 'bon': 4,
    'nam': 5, 'sau': 6, 'bay': 7, 'tam': 8, 'chin': 9, 'muoi': 10,
    'muoi mot': 11, 'muoi hai': 12,
}
LEGACY_SUFFIX = re.compile(r'\s+(cu|dia gioi cu|legacy|old|truoc sap nhap|truoc 2025)$')
CURRENT_SUFFIX = re.compile(r'\s+(moi|current|new|sau sap nhap|sau 2025)$')

def normalize(value):
    text=unicodedata.normalize('NFD',str(value or '').casefold().replace('đ','d'))
    return ' '.join(re.findall(r'[a-z0-9]+',''.join(c for c in text if not unicodedata.combining(c))))

def area_key(value,level):
    text=normalize(value)
    text=re.sub(r'\s+(dia gioi cu|truoc sap nhap|truoc 2025|sau sap nhap|sau 2025|legacy|current|old|new|cu|moi)$','',text)
    if level=='district':text=re.sub(r'^(?:quan\s*|huyen\s+|district\s*|q\s*(?=\d)|thanh pho\s+|tp\s+)','',text)
    else:text=re.sub(r'^(?:phuong\s*|ward\s*|xa\s+|commune\s+|dac khu\s+|p\s*(?=\d))','',text)
    return ' '.join(text.split())

def lookup_name(label, level):
    if level == 'district':
        label = re.sub(r'^\s*q\.\s*', 'Quận ', label, flags=re.IGNORECASE)
        key = area_key(label, level)
        if key in DISTRICT_NUMBERS:
            return re.sub(rf'\b{re.escape(key)}\b', str(DISTRICT_NUMBERS[key]), normalize(label), count=1)
    if level == 'ward':
        return re.sub(r'^\s*p\.\s*', 'Phường ', label, flags=re.IGNORECASE)
    return label

def point_on_segment(x,y,a,b):
    ax,ay=a[:2];bx,by=b[:2]
    cross=(x-ax)*(by-ay)-(y-ay)*(bx-ax)
    return abs(cross)<=1e-12 and min(ax,bx)-1e-11<=x<=max(ax,bx)+1e-11 and min(ay,by)-1e-11<=y<=max(ay,by)+1e-11

def ring_location(x,y,ring):
    """Return 0 outside, 1 inside, 2 on the ring boundary."""
    inside=False
    for a,b in zip(ring,[*ring[1:],ring[0]]):
        if point_on_segment(x,y,a,b):return 2
        ax,ay=a[:2];bx,by=b[:2]
        if (ay>y)!=(by>y) and x<(bx-ax)*(y-ay)/(by-ay)+ax:inside=not inside
    return int(inside)

def geometry_covers(geometry,longitude,latitude):
    polygons=[geometry['coordinates']] if geometry['type']=='Polygon' else geometry['coordinates']
    for polygon in polygons:
        exterior=ring_location(longitude,latitude,polygon[0])
        if exterior==2:return True
        if not exterior:continue
        holes=[ring_location(longitude,latitude,ring) for ring in polygon[1:]]
        if 2 in holes or not any(holes):return True
    return False

def valid_point(poi):
    lat,lon=poi.get('latitude'),poi.get('longitude')
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in [lat,lon]):return None
    if not (-90<=lat<=90 and -180<=lon<=180):return None
    return lon,lat


def validate_location_context(context):
    """Application context chooses GPS OR administrative scope, never both."""
    if not isinstance(context,dict):
        raise ValueError('Location context must be an object')
    if context.get('origin') is not None:
        if any(context.get(k) is not None for k in ('city','ward','district','current_location')):
            raise ValueError('Landmark origin requires all other location context fields to be null')
        origin=context['origin']
        if not isinstance(origin,dict) or valid_point(origin) is None or not isinstance(origin.get('landmark'),str) or not origin['landmark'].strip():
            raise ValueError('Landmark origin requires a name and valid coordinates')
    if context.get('current_location') is not None:
        if any(context.get(k) is not None for k in ('city','ward','district')):
            raise ValueError('current_location requires city, ward and district to be null')
        if not isinstance(context['current_location'],dict) or valid_point(context['current_location']) is None:
            raise ValueError('current_location requires valid latitude and longitude')

class BoundaryRegistry:
    def __init__(self,path=BOUNDARY_PATH):
        self.path=Path(path);raw=self.path.read_bytes();self.sha256=hashlib.sha256(raw).hexdigest()
        rows=[json.loads(line) for line in raw.decode('utf-8-sig').splitlines() if line.strip()]
        self.metadata=rows[0]['metadata']
        self.features=[dict(properties={k:v for k,v in area.items() if k!='geometry'},geometry=area['geometry'])
                       for area in rows[1:]]
        for f in self.features:
            if f['geometry']['type'] not in {'Polygon','MultiPolygon'}:raise ValueError('Unsupported boundary geometry')

    def resolve(self,label,level):
        hits = self._resolve_alias(label, level)
        if hits or not isinstance(label, str):
            return hits
        lookup = lookup_name(label, level)
        return hits if lookup == label else self._resolve_alias(lookup, level)

    def _resolve_alias(self,label,level):
        text=normalize(label)
        if level=='city':
            base=re.sub(r'\s+(cu|legacy|old|truoc sap nhap|truoc 2025)$','',text)
            if base not in HCM_ALIASES:return []
            return [f for f in self.features if f['properties']['level']=='city'
                    and f['properties']['area_id']=='city_hcm_pre_merger']
        legacy=bool(LEGACY_SUFFIX.search(text))
        current=bool(CURRENT_SUFFIX.search(text))
        if legacy and current:return []
        era='legacy_22' if level=='district' else ('legacy_ward' if legacy else 'current_2025')
        if level=='district' and current:return []
        key=area_key(label,level)
        matches=[]
        for f in self.features:
            p=f['properties']
            if p['level']!=level or p['era']!=era:continue
            # Keep commune vs ward distinctions if explicitly supplied.
            if level=='ward':
                if text.startswith('xa ') and not normalize(p['name']).startswith('xa '):continue
                if text.startswith(('phuong ','ward ')) and not normalize(p['name']).startswith('phuong '):continue
            if any(area_key(a,level)==key for a in [p['name'],*p.get('aliases',[])]):matches.append(f)
        if len(matches)>1:
            # Preserve meaningful accents (Thanh An vs Thạnh An) when supplied.
            def literal(s):
                return re.sub(r'^(phường|ward|xã|commune|đặc khu)\s+','',unicodedata.normalize('NFC',s).casefold()).strip()
            exact=[f for f in matches if literal(f['properties']['name'])==literal(label)]
            if exact:return exact
        return matches

    def suggestions(self, label, level):
        from travel_agent.recommendation.retriever.hybrid_search import bm25_rank

        hits = self.resolve(label, level)
        if hits:
            return tuple(feature['properties']['name'] for feature in hits)
        lookup = lookup_name(label, level)
        normalized = normalize(lookup)
        if level == 'district' and CURRENT_SUFFIX.search(normalized):
            return ()
        era = {'city': 'legacy_pre_2025', 'district': 'legacy_22',
               'ward': 'legacy_ward' if LEGACY_SUFFIX.search(normalized) else 'current_2025'}[level]
        records = [{'_id': p['area_id'], 'canonical_name': p['name'],
                    'description': ' '.join(area_key(alias, level) for alias in p.get('aliases', ()))
                    } for feature in self.features if (p := feature['properties'])['level'] == level and p['era'] == era]
        query = area_key(lookup, level)
        indexes = bm25_rank(records, query, 3, tokenize=lambda value: normalize(value).split())
        return tuple(records[i]['canonical_name'] for i in indexes)

    @staticmethod
    def summary(feature):
        p=feature['properties']
        return {k:p[k] for k in ['area_id','name','level','era','bbox','inside_point','source']}

    @staticmethod
    def covers(feature,point):
        x,y=point;west,south,east,north=feature['properties']['bbox']
        return west<=x<=east and south<=y<=north and geometry_covers(feature['geometry'],x,y)

    def filter(self,records,district=None,ward=None,city=None):
        # Apply both explicit local boundaries. A city alone uses its own polygon.
        selected = [('district', district), ('ward', ward)] if district or ward else [('city', city)]
        chosen=[]
        meta=dict(status='resolved',basis='administrative_polygon',boundary_file=self.path.name,
            boundary_sha256=self.sha256,boundary_version=self.metadata['schema_version'],areas=[],
            limitations=[],distances_m={},input_count=len(records),invalid_coordinate_count=0)
        for level,label in selected:
            if not label:continue
            hits=self.resolve(label,level)
            if len(hits)>1 and chosen:
                def overlaps(a,b):
                    aw,as_,ae,an=a['properties']['bbox'];bw,bs,be,bn=b['properties']['bbox']
                    return max(aw,bw)<=min(ae,be) and max(as_,bs)<=min(an,bn)
                hits=[f for f in hits if all(overlaps(f,previous) for previous in chosen)]
            if len(hits)!=1:
                suggestions = self.suggestions(label, level)
                meta.update(status='needs_clarification',output_count=0,
                    unresolved_area=dict(level=level,requested=label,candidates=[self.summary(f) for f in hits],
                                         suggestions=suggestions))
                message = f'Chưa xác định được địa giới cho {label}. Bạn muốn tìm ở khu vực nào?'
                if suggestions:
                    message = f'Chưa xác định được địa giới cho {label}. Bạn có muốn chọn {", ".join(suggestions)}?'
                meta['limitations']=[message]
                return [],meta
            chosen.append(hits[0]);meta['areas'].append(self.summary(hits[0]))
        pool=[]
        for record in records:
            point=valid_point(record.get('poi',record))
            if point is None:meta['invalid_coordinate_count']+=1;continue
            if all(self.covers(f,point) for f in chosen):pool.append(record)
        meta['output_count']=len(pool)
        if meta['invalid_coordinate_count']:
            meta['limitations'].append(f"{meta['invalid_coordinate_count']} hồ sơ thiếu tọa độ hợp lệ nên không được đưa vào lọc polygon.")
        meta['limitations'].append('Ranh giới từ bộ dữ liệu GIS có ghi nguồn; dùng tọa độ POI đã lưu, không phải xác nhận địa giới pháp lý tại thực địa.')
        return pool,meta

@lru_cache(maxsize=1)
def registry():
    return BoundaryRegistry()

def filter_named_boundaries(records,location,context=None):
    """Use explicit local boundaries or the pre-merger city polygon."""
    if location.district or location.ward:
        return registry().filter(records,district=location.district,ward=location.ward)
    city=location.city or (context or {}).get('city')
    if not city:return None
    return registry().filter(records,district=location.district,ward=location.ward,city=city)
