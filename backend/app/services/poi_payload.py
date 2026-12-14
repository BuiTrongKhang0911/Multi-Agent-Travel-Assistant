"""Expose canonical POI ObjectId strings in mobile payloads."""

from copy import deepcopy

from travel_agent.poi_identity import canonical_poi_id, poi_identity


def mobile_poi(record):
    point = dict(record)
    identity = poi_identity(point) or point.get("poi_id") or point.get("id")
    for key in ("fsq_place_id", "poi_id", "id"):
        point.pop(key, None)
    if isinstance(identity, str):
        point["_id"] = canonical_poi_id(identity)
    return point


def mobile_plan(payload):
    result = deepcopy(payload)
    if not isinstance(result, dict):
        return result
    plan = result.get("plan", result)
    if not isinstance(plan, dict):
        return result
    if isinstance(plan.get("hotel"), dict):
        plan["hotel"] = mobile_poi(plan["hotel"])
    days = plan.get("days")
    for day in days if isinstance(days, list) else ():
        if isinstance(day, dict) and isinstance(day.get("events"), list):
            day["events"] = [mobile_poi(event) if isinstance(event, dict) else event for event in day["events"]]
    context = plan.get("revision_context")
    resolved = context.get("resolved") if isinstance(context, dict) else None
    if isinstance(resolved, dict):
        for name, ids in resolved.items():
            if isinstance(ids, list):
                resolved[name] = [canonical_poi_id(value) if isinstance(value, str) else value for value in ids]
    return result
