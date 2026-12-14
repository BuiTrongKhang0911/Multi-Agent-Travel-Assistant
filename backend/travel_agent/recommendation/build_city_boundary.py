"""Offline build: dissolve the existing 22 legacy districts into pre-merger HCMC.

Shapely is needed only to rebuild this artifact, not to run the polygon filter.
"""
import hashlib
import json
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shapely.geometry import shape, mapping
from shapely.ops import unary_union

from travel_agent.paths import HCM_BOUNDARIES


def main():
    path = HCM_BOUNDARIES
    rows=[json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    districts=[r for r in rows[1:] if r['level']=='district' and r['era']=='legacy_22']
    assert len(districts)==22
    shapes=[shape(r['geometry']) for r in districts]
    assert all(g.is_valid for g in shapes),'Repair the district source explicitly before union; no silent geometry changes'
    merged=unary_union(shapes)
    assert merged.is_valid and merged.geom_type in {'Polygon','MultiPolygon'}
    assert all(merged.covers(g) for g in shapes)
    point=merged.representative_point()
    source_hash=hashlib.sha256(json.dumps(districts,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    city=dict(area_id='city_hcm_pre_merger',name='Thành phố Hồ Chí Minh (trước sáp nhập)',
              level='city',era='legacy_pre_2025',city='Ho Chi Minh City',
              aliases=['Ho Chi Minh City','TP.HCM','TP HCM','Thành phố Hồ Chí Minh','Hồ Chí Minh','Sài Gòn','Saigon'],
              bbox=list(merged.bounds),inside_point=dict(latitude=point.y,longitude=point.x),
              source='city_union_legacy_22',geometry=mapping(merged))
    metadata=rows[0]['metadata']
    metadata['schema_version']=4
    metadata['sources']['city_union_legacy_22']=dict(
        method='Exact unary union of the 22 existing legacy_22 district polygons; no buffer or simplification',
        scope='Pre-2025-merger Ho Chi Minh City only, including Can Gio and Cu Chi; no Binh Duong or Ba Ria-Vung Tau expansion',
        constituent_area_ids=[r['area_id'] for r in districts],constituent_rows_sha256=source_hash,
        inherited_source='districts_2020')
    output=[rows[0],city,*[r for r in rows[1:] if r.get('area_id')!='city_hcm_pre_merger']]
    path.write_text(''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in output),encoding='utf-8')
    print(json.dumps(dict(city=city['name'],type=merged.geom_type,legacy_districts=len(districts),rows=len(output)),ensure_ascii=False))


if __name__=='__main__':main()
