"""Offline administrative polygons, address fallback and straight-line distance."""

from travel_agent.poi_identity import poi_identity

import math
import re
import unicodedata
from ..area_registry import filter_named_boundaries, validate_location_context


def normalize(value):
    value = unicodedata.normalize("NFD", str(value or "").casefold().replace("đ", "d"))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", value))


def component(value, kind):
    text = normalize(value)
    if kind == "city" and text in {"tp hcm", "tphcm", "hcm", "ho chi minh",
                                  "ho chi minh city", "thanh pho ho chi minh", "saigon", "sai gon"}:
        return "ho chi minh city"
    prefixes = {"city": r"^(thanh pho|tp|city) ", "district": r"^(?:(?:quan|district|huyen) |q ?(?=\d))",
                "ward": r"^(?:(?:phuong|ward|xa) |p ?(?=\d))"}
    return re.sub(prefixes[kind], "", text)


def address_matches(poi, location):
    for kind in ["city", "district", "ward"]:
        requested = getattr(location, kind)
        if not requested:
            continue
        expected = component(requested, kind)
        stored = poi.get(kind)
        if stored:
            if component(stored, kind) != expected:
                return False
        else:
            # Only explicit components in a full address, never bare digit matches.
            parts = re.split(r"[,;]", poi.get("address") or "")
            prefixes = {"district": r"^(?:(?:quan|district|huyen) |q ?(?=\d))",
                        "ward": r"^(?:(?:phuong|ward|xa) |p ?(?=\d))", "city": r"."}
            if not any(re.match(prefixes[kind], normalize(p)) and component(p, kind) == expected for p in parts):
                return False
    return True


def coordinates(poi):
    lat, lon = poi.get("latitude"), poi.get("longitude")
    if isinstance(lat, bool) or isinstance(lon, bool):
        return None
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return None
    if not math.isfinite(lat) or not math.isfinite(lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def distance_m(origin, target):
    lat1, lon1, lat2, lon2 = map(math.radians, (*origin, *target))
    a = math.sin((lat2 - lat1) / 2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2 - lon1) / 2)**2
    return 6371008.8 * 2 * math.asin(math.sqrt(min(1.0, max(0.0, a))))


def named_pool(records,location,context):
    # Only the explicitly curated root source is authoritative for city-wide
    # HCMC searches. Arbitrary/mixed datasets retain the geometric fallback.
    # District/ward and GPS/radius searches still enforce their own boundaries.
    from .data_loader import HCMC_SCOPE
    city = location.city or (context or {}).get('city')
    if (not location.district and not location.ward
            and component(city, 'city') == 'ho chi minh city'
            and records and all(r.get('_source_scope') == HCMC_SCOPE for r in records)):
        return list(records), dict(status='resolved', basis='curated_city_dataset',
            dataset_scope=HCMC_SCOPE, input_count=len(records), output_count=len(records),
            areas=[], distances_m={}, limitations=[
                'City scope is the curated HCMC tourism dataset, including selected nearby attractions; not an administrative boundary.'])
    resolved=filter_named_boundaries(records,location,context)
    if resolved is None:
        pool=[r for r in records if address_matches(r.get('poi',r),location)]
        return pool,dict(status='resolved',basis='stored_address_components_not_boundary_verification',
            limitations=['Khu vực này chưa dùng polygon; lọc theo thành phần địa chỉ đã lưu.'],distances_m={})
    return resolved


def filter_geography(records, location, context=None, default_radius_m=3000):
    context = {} if context is None else context
    validate_location_context(context)
    if location is None:
        return records, {"status": "legacy_unfiltered", "limitations": [], "distances_m": {}}
    meta = {"status": "resolved", "location": location.model_dump(), "limitations": [], "distances_m": {}}
    def hold(message):
        meta.update(status="needs_clarification", limitations=[message])
        return [], meta
    if location.mode == "named_area":
        pool,area_meta=named_pool(records,location,context)
        meta.update(area_meta)
        if meta['status']!='resolved':return pool,meta
        if not pool:
            return hold("Không có POI khớp khu vực đã yêu cầu; vui lòng làm rõ khu vực, không tự mở rộng tìm kiếm.")
        return pool, meta
    if location.mode == "near_place":
        matches = {}
        anchors,anchor_area=named_pool(records,location,context)
        meta['anchor_area']=anchor_area
        if anchor_area['status']!='resolved':return hold('; '.join(anchor_area['limitations']))
        for r in anchors:
            poi = r.get("poi", r)
            if normalize(poi.get("canonical_name")) == normalize(location.landmark):
                matches.setdefault(poi_identity(poi), poi)
        if len(matches) != 1:
            return hold("Chưa xác định được duy nhất mốc địa điểm trong DB; vui lòng cung cấp tên hoặc địa chỉ cụ thể hơn.")
        anchor = next(iter(matches.values()))
        origin = coordinates(anchor)
        meta["anchor_poi_id"] = poi_identity(anchor)
    else:
        origin = coordinates(context.get("current_location") or {})
        if not origin:
            if location.radius_m is not None:
                return hold("Cần vị trí GPS để kiểm tra bán kính đã yêu cầu; vui lòng cung cấp vị trí.")
            city = context.get("city")
            if not city:
                return hold("Chưa có vị trí GPS hoặc thành phố đã chọn; bạn muốn tìm ở đâu?")
            from ..planner.family_selector import LocationInput
            fallback = LocationInput(mode="named_area", city=city)
            pool, meta = filter_geography(records, fallback, context, default_radius_m)
            meta["fallback"] = "selected_city_without_gps"
            if meta['status'] == 'resolved':
                meta['limitations'].append('Không có GPS; tìm trong thành phố đã chọn, chưa xác định gần người dùng.')
            return pool, meta
    if not origin:
        return hold("Mốc địa điểm chưa có tọa độ hợp lệ; chưa thể kiểm tra bán kính.")
    if not isinstance(default_radius_m,(int,float)) or isinstance(default_radius_m,bool) or not math.isfinite(default_radius_m) or default_radius_m<=0:
        raise ValueError('Default radius must be a positive finite distance in meters')
    radius = location.radius_m or default_radius_m
    meta.update(radius_m=radius, radius_basis="user" if location.radius_m else "application_default",
                basis="haversine_stored_coordinates")
    meta["limitations"] = ["Khoảng cách đường thẳng từ tọa độ cung cấp, không phải quãng đường di chuyển; tọa độ DB chưa được kiểm chứng lại."]
    if location.radius_m is None:
        meta["limitations"].append(f"Bán kính mặc định của bản thử nghiệm: {radius} m.")
    pool = []
    for r in records:
        poi = r.get("poi", r)
        point = coordinates(poi)
        if point:
            distance = distance_m(origin, point)
            if distance <= radius:
                pool.append(r)
                meta["distances_m"][poi_identity(poi)] = round(distance, 1)
    return pool, meta
