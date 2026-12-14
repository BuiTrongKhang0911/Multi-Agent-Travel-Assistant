"""Filter a fame request using only the stored, strict boolean POI label."""

from travel_agent.poi_identity import poi_identity


def filter_well_known(records,required=False):
    if type(required) is not bool:raise ValueError('well_known must be a JSON boolean')
    counts=dict(known_true=0,known_false=0,missing_or_invalid=0)
    pool=[];excluded_ids=[]
    for record in records:
        poi=record.get('poi',record);value=poi.get('well_known')
        key='known_true' if value is True else 'known_false' if value is False else 'missing_or_invalid'
        counts[key]+=1
        if not required or value is True:pool.append(record)
        else:excluded_ids.append(poi_identity(poi))
    audit=dict(requested=required,basis='stored_well_known_boolean',input_count=len(records),output_count=len(pool),
        excluded_count=len(records)-len(pool),excluded_ids=excluded_ids,**counts,limitations=[])
    if required and counts['missing_or_invalid']:
        audit['limitations'].append(f"{counts['missing_or_invalid']} hồ sơ thiếu nhãn well_known hợp lệ nên chưa đủ bằng chứng để đáp ứng yêu cầu nổi tiếng.")
    if required and not pool:
        audit['limitations'].append('Không có POI được gắn well_known=true trong khu vực/family đã lọc; không tự mở rộng hoặc suy ra nổi tiếng từ rating.')
    return pool,audit
