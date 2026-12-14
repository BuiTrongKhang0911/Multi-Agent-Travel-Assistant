"""Preview a one-stop replacement with all other stops and their order fixed."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator, AliasChoices, BaseModel, ConfigDict, Field, model_validator

from travel_agent.planning import config
from travel_agent.planning.grounding import Day, Grounded
from travel_agent.planning.kb import travel
from travel_agent.poi_identity import canonical_poi_id
from travel_agent.planning.kb.ticket_select import select_ticket
from travel_agent.planning.text import fold, to_clock
from travel_agent.planning.verify import verify

from .poi_payload import mobile_plan
from .route_data import get_live_store

MAX_OPTIONS = 8
PoiId = Annotated[str, AfterValidator(canonical_poi_id)]


class Stop(BaseModel):
    model_config = ConfigDict(extra="allow")
    poi_id: PoiId = Field(min_length=1, max_length=150, validation_alias=AliasChoices("_id", "poi_id"))
    kind: Literal["sight", "breakfast", "lunch", "dinner"]
    start: int = Field(ge=0, le=2880)
    end: int = Field(ge=0, le=2880)
    onsite_meals: list[Literal["breakfast", "lunch", "dinner"]] = Field(default_factory=list, max_length=3)
    cost_vnd: int | None = Field(default=None, ge=0)
    onsite_cost_vnd: int | None = Field(default=None, ge=0)


class PlanDay(BaseModel):
    model_config = ConfigDict(extra="allow")
    day: int = Field(ge=1, le=30)
    weekday: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    leave: int = Field(ge=0, le=2880)
    window_end: int | None = Field(default=None, ge=0, le=2880)
    events: list[Stop] = Field(max_length=50)


class Hotel(BaseModel):
    model_config = ConfigDict(extra="allow")
    poi_id: PoiId = Field(min_length=1, max_length=150, validation_alias=AliasChoices("_id", "poi_id"))
    cost_vnd: int = Field(default=0, ge=0)


class PlanForEdit(BaseModel):
    model_config = ConfigDict(extra="allow")
    days: list[PlanDay] = Field(min_length=1, max_length=30)
    hotel: Hotel | None = None
    travelers: int | None = Field(default=None, ge=1, le=100)
    revision_context: dict | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_plan(cls, value):
        return mobile_plan(value) if isinstance(value, dict) else value


class EditTarget(BaseModel):
    plan: PlanForEdit
    day: int = Field(ge=1, le=30)
    poi_id: PoiId = Field(min_length=1, max_length=150, validation_alias=AliasChoices("_id", "poi_id"))


class Search(EditTarget):
    query: str = Field(default="", max_length=160)


class Preview(EditTarget):
    replacement_id: PoiId = Field(min_length=1, max_length=150)


class CannotReplace(ValueError):
    pass


class InvalidRouteEdit(ValueError):
    pass


def _position(request, store):
    day = next((day for day in request.plan.days if day.day == request.day), None)
    index = next((i for i, stop in enumerate(day.events) if stop.poi_id == request.poi_id), None) if day else None
    if index is None:
        raise CannotReplace("Điểm cần đổi không nằm trong ngày đã chọn.")
    used = {event.poi_id for item in request.plan.days for event in item.events}
    hotel = request.plan.hotel
    if hotel:
        used.add(hotel.poi_id)
    if not used <= store.pois.keys():
        raise CannotReplace("Lịch có địa điểm ngoài danh mục hiện tại.")
    return day, index, used, store.pois[hotel.poi_id] if hotel else None


def _context(plan, original, replacement):
    context = deepcopy(plan.revision_context)
    if not context:
        return None
    days = [Day(**day) for day in context["days"]]
    people = context["people"]
    if not 0 < len(people) <= 100:
        raise CannotReplace("Không xác định được số người trong lịch.")
    spec = context["spec"]
    resolved = context["resolved"]
    # Replacing a named visit updates that visit. Independent requirements (e.g. budget)
    # still use their original parameters and resolved POIs.
    for requirement in spec["requirements"]:
        params = requirement["params"]
        if requirement["template"] not in {"visit", "only"}:
            continue

        def replace_name(name):
            if resolved.get(name) != [original.poi_id]:
                return name
            key = replacement.name if replacement.name not in resolved else "Địa điểm thay thế " + replacement.id
            resolved[key] = [replacement.id]
            return key

        if requirement["template"] == "visit":
            name = params["name"]
            params["name"] = replace_name(name)
            if name != params["name"]:
                requirement["source_text"] = "Ghé " + replacement.name
        elif "names" in (params.get("filter") or {}):
            params["filter"]["names"] = [replace_name(name) for name in params["filter"]["names"]]
    return Grounded(spec, days, people, len(people), resolved=resolved), context


def _replacement_stop(original, poi, weekday, people, on_date):
    onsite = original.onsite_meals
    if original.kind != "sight":
        if not poi.serves_main_meal or not poi.meal_periods.get(original.kind):
            raise CannotReplace("Địa điểm này chưa có dữ liệu phục vụ bữa ăn cần xếp.")
        duration = config.MEALS[original.kind][2]
        cost = round(poi.meal_cost * len(people)) if poi.meal_cost is not None and people else None
        return {"kind": original.kind, "duration": duration, "cost_vnd": cost, "dish_tags": poi.dish_tags}

    if not set(onsite) <= set(poi.onsite_meals):
        raise CannotReplace("Điểm này không phục vụ bữa ăn đã xếp tại điểm cũ.")
    # On older plans, try the nominal adult ticket to identify visit duration only.
    ticket = select_ticket(poi.raw, people or [{"kind": "adult"}], weekday=weekday, on_date=on_date)
    if not ticket:
        raise CannotReplace("Chưa tìm được vé phù hợp cho điểm này vào ngày đã chọn.")
    minimum, maximum = poi.duration_for(ticket["variant"])
    if minimum is None or maximum is None:
        raise CannotReplace("Chưa có dữ liệu thời lượng tham quan cho điểm này.")
    onsite_minimum = max((config.MEALS[kind][2] + 30 for kind in onsite), default=0)
    duration = max(minimum, onsite_minimum)
    if duration > maximum:
        raise CannotReplace("Thời lượng tham quan không đủ để giữ bữa ăn tại điểm.")
    return {
        "kind": "sight", "duration": duration, "ticket_variant": ticket["variant"],
        "ticket_covers": ticket["covers"],
        "cost_vnd": round(ticket["total_vnd"]) if people else None,
        "max_person_vnd": round(max(p["amount_vnd"] for p in ticket["per_person"])) if people else None,
        "onsite_meals": onsite,
        "onsite_cost_vnd": round(poi.onsite_cost * len(people)) if people and poi.onsite_cost is not None
        else (None if onsite else 0),
        "estimate": True,
    }


def _movement(origin, destination, people):
    minutes, km = travel.between(origin, destination) if origin and destination else (0, 0)
    return minutes, km, travel.fare(km, people) if people and km else (0 if not km else None)


def _schedule(day, replacements, index, store, depot, party_size, prefer_existing, window_end):
    current, previous = day.leave, depot
    events = []
    for pos, raw in enumerate(replacements):
        event = dict(raw)
        poi = store.pois[event["poi_id"]]
        minutes, km, fare = _movement(previous, poi, party_size)
        access = config.ACCESS_MINUTES if event["kind"] == "sight" else 0
        duration = event["duration"]
        earliest, latest = current + minutes + access, window_end - duration
        meal = config.MEALS.get(event["kind"])
        if meal:
            earliest, latest = max(earliest, meal[0]), min(latest, meal[1])
        for name in event.get("onsite_meals", []):
            lo, hi, meal_duration = config.MEALS[name]
            earliest, latest = max(earliest, lo + meal_duration - duration), min(latest, hi)
        if prefer_existing and pos != index:
            earliest = max(earliest, day.events[pos].start)
        intervals = poi.intervals(day.weekday)
        start = next((max(earliest, a) for a, b in intervals
                      if max(earliest, a) <= min(latest, b - duration)), None)
        if start is None:
            raise CannotReplace(f"Không xếp được {poi.name} vào giờ mở cửa và khung giờ của chuyến đi.")
        end = start + duration
        event.update(name=poi.name, latitude=poi.lat, longitude=poi.lon, address=poi.raw.get("address"),
                     arrival=current + minutes, start=start, end=end, travel_minutes=minutes, travel_km=km,
                     fare_vnd=fare, wait_minutes=start - current - minutes - access)
        events.append(event)
        current, previous = end, poi
    back, km, fare = _movement(previous, depot, party_size)
    if current + back > window_end:
        raise CannotReplace(f"Lịch sẽ về lúc {to_clock(current + back)}, sau mốc {to_clock(window_end)}.")
    return {**day.model_dump(), "events": events, "return": current + back, "return_travel_minutes": back,
            "return_fare_vnd": fare, "return_travel_km": km}


def _prices(plan, original_day, new_day):
    prior = plan.get("costs") or {}
    old_events, new_events = original_day.events, new_day["events"]
    old_items = [e.cost_vnd for e in old_events] + [e.onsite_cost_vnd for e in old_events if e.onsite_meals]
    new_items = [e["cost_vnd"] for e in new_events] + [e["onsite_cost_vnd"] for e in new_events if e.get("onsite_meals")]
    old_travel = [getattr(e, "fare_vnd", None) for e in old_events] + [getattr(original_day, "return_fare_vnd", None)]
    new_travel = [e["fare_vnd"] for e in new_events] + [new_day["return_fare_vnd"]]
    values = [*old_items, *new_items, *old_travel, *new_travel, *(prior.get(key) for key in ("hotel", "food", "tickets", "transport", "total"))]
    if any(type(value) is not int for value in values):
        return None
    tickets = prior["tickets"] + sum(new["cost_vnd"] - old.cost_vnd for old, new in zip(old_events, new_events) if old.kind == "sight")
    food = prior["food"] + sum(new_items) - sum(old_items) - (tickets - prior["tickets"])
    transport = prior["transport"] + sum(new_travel) - sum(old_travel)
    return {"hotel": prior["hotel"], "tickets": tickets, "food": food, "transport": transport,
            "total": prior["hotel"] + tickets + food + transport}


def _preview(request, poi, position, store):
    day, index, _, depot = position
    original = day.events[index]
    grounded = _context(request.plan, original, poi)
    if grounded:
        g, saved_context = grounded
        people = g.people
        grounded_day = next(d for d in g.days if d.index == day.day)
        window = grounded_day.end
        start_date = g.spec.get("core", {}).get("start_date")
        if start_date:
            start_date = (date.fromisoformat(start_date) + timedelta(days=day.day - 1)).isoformat()
    else:
        people = [{"kind": "adult"}] * (request.plan.travelers or 0)
        g = saved_context = start_date = None
        window = day.window_end if day.window_end is not None else getattr(day, "return", config.DEFAULT_DAY_END)
    replacement = _replacement_stop(original, poi, day.weekday, people, start_date)
    ordered = [{**stop.model_dump(), "duration": stop.end - stop.start} for stop in day.events]
    ordered[index] = {**replacement, "poi_id": poi.id}
    if any(stop["duration"] <= 0 for stop in ordered):
        raise CannotReplace("Lịch cũ có thời lượng ghé không hợp lệ.")

    original_plan = request.plan.model_dump(exclude_unset=True)
    feasible = None
    failures = []
    for preserve_hours in (True, False):
        try:
            adjusted = _schedule(day, ordered, index, store, depot, len(people), preserve_hours, window)
        except CannotReplace as error:
            failures = [str(error)]
            continue
        plan = deepcopy(original_plan)
        plan["days"] = [adjusted if item["day"] == day.day else item for item in plan["days"]]
        costs = _prices(plan, day, adjusted)
        plan["costs"] = costs or {}
        warnings = []
        check = None
        if g:
            check = verify(store, g, plan) if costs else None
            if check is None:
                failures = ["Chưa đủ dữ liệu giá để kiểm tra các yêu cầu của lịch gốc."]
                continue
            previous_checks = {r["id"]: r["status"] for r in (original_plan.get("check") or {}).get("requirements", [])}
            previous_errors = set((original_plan.get("check") or {}).get("environment_errors", []))
            failures = [error for error in check["environment_errors"] if error not in previous_errors]
            warnings.extend(error for error in check["environment_errors"] if error in previous_errors)
            for rule in check["requirements"]:
                if rule["kind"] != "hard" or rule["status"] == "pass":
                    continue
                message = " · ".join(filter(None, (rule.get("source_text"), rule.get("evidence"))))
                if rule["status"] != previous_checks.get(rule["id"]):
                    failures.append(message or "Có điều kiện bắt buộc chưa được xác nhận.")
                else:
                    warnings.append(message or "Lịch còn điều kiện cần xác nhận.")
            if failures:
                continue
        else:
            warnings.append("Lịch cũ thiếu dữ liệu ràng buộc gốc. Đã kiểm tra khung giờ, giờ mở cửa và chặng đi.")
            if request.plan.travelers:
                warnings.append("Giá vé dùng ước tính theo nhóm người lớn.")
        if not costs:
            warnings.append("Chưa đủ dữ liệu để tính tổng chi phí mới.")
        if (poi.raw.get("opening_hours") or {}).get("status") != "source_listed":
            warnings.append("Giờ mở cửa của điểm thay thế cần xác nhận.")
        feasible = (plan, adjusted, costs, check, warnings)
        break
    if not feasible:
        return {"can_apply": False, "issues": list(dict.fromkeys(failures))}

    plan, adjusted, costs, check, warnings = feasible
    for key in ("status", "objective", "solver_seconds", "violated", "source"):
        plan.pop(key, None)
    plan.update(edited=True, check=check, revision_context=saved_context,
                planning_status="partial" if warnings or (check and not check["environment_ok"]) else "complete")
    old_route = [store.pois[event.poi_id] for event in day.events]
    new_route = [store.pois[event["poi_id"]] for event in adjusted["events"]]

    def line(points):
        route = [depot, *points, depot] if depot else points
        return [[place.lon, place.lat] for place in route]

    def totals(points):
        route = [depot, *points, depot] if depot else points
        legs = [travel.between(origin, dest) for origin, dest in zip(route, route[1:])]
        return {"minutes": sum(leg[0] for leg in legs), "km": round(sum(leg[1] for leg in legs), 3)}

    original_poi = store.pois[original.poi_id]
    marks = [(place, "M" if i == index else str(i + 1)) for i, place in enumerate(new_route)]
    marks.append((original_poi, "C"))
    if depot:
        marks.append((depot, "K"))
    return {"can_apply": True, "plan": mobile_plan(plan), "warnings": warnings, "old": totals(old_route),
            "new": totals(new_route), "old_cost": (original_plan.get("costs") or {}).get("total"),
            "new_cost": costs["total"] if costs else None, "old_line": line(old_route), "new_line": line(new_route),
            "places": [{"_id": p.id, "name": p.name, "longitude": p.lon, "latitude": p.lat, "label": label}
                       for p, label in marks]}


def _matches(poi, query):
    name = fold(poi.name)
    fields = " ".join((name, fold(poi.raw.get("address")), *(fold(a) for a in poi.raw.get("aliases") or [])))
    return name.startswith(query), all(word in fields for word in query.split())


def _requested_poi_ids(request):
    ids = {event.poi_id for day in request.plan.days for event in day.events}
    if request.plan.hotel:
        ids.add(request.plan.hotel.poi_id)
    return ids


def options(request: Search):
    current = next((event for day in request.plan.days if day.day == request.day
                    for event in day.events if event.poi_id == request.poi_id), None)
    if current is None:
        raise CannotReplace("Điểm cần đổi không nằm trong ngày đã chọn.")
    requested_role = "sightseeing" if current.kind == "sight" else "food"
    store = get_live_store(ids=_requested_poi_ids(request), role=requested_role)
    position = _position(request, store)
    day, index, used, _ = position
    old = store.pois[request.poi_id]
    kind = day.events[index].kind
    role = "sightseeing" if kind == "sight" else "food"
    query = fold(request.query)
    if request.query.strip() and not query:
        return {"options": []}
    matches = []
    for poi in store.by_role(role, schedulable=False):
        if poi.id in used:
            continue
        prefix, match = _matches(poi, query)
        if match and (query or poi.schedulable and poi.intervals(day.weekday)):
            wrong_meal = kind != "sight" and not poi.meal_periods.get(kind)
            key = (not prefix, wrong_meal, poi.category != old.category,
                   travel.haversine_km((old.lat, old.lon), (poi.lat, poi.lon)), poi.id)
            matches.append((key, poi))
    result = []
    for _, poi in sorted(matches)[:(MAX_OPTIONS if query else 40)]:
        if not query:
            # Surface suggestions that fit. Exact searches still let the preview explain a conflict.
            try:
                proposal = _preview(request, poi, position, store)
            except CannotReplace:
                continue
            except (KeyError, TypeError, ValueError, StopIteration):
                raise InvalidRouteEdit("Dữ liệu kiểm tra của lịch không hợp lệ.") from None
            if not proposal["can_apply"]:
                continue
        result.append({"_id": poi.id, "name": poi.name, "address": poi.raw.get("address")})
        if len(result) == MAX_OPTIONS:
            break
    return {"options": result}


def preview(request: Preview):
    store = get_live_store(ids={*_requested_poi_ids(request), request.replacement_id})
    try:
        position = _position(request, store)
        day, index, used, _ = position
        poi = store.pois.get(request.replacement_id)
        role = "sightseeing" if day.events[index].kind == "sight" else "food"
        if not poi or poi.id in used or poi.role != role:
            raise CannotReplace("Chọn một điểm cùng loại và chưa có trong lịch.")
        return _preview(request, poi, position, store)
    except CannotReplace as error:
        return {"can_apply": False, "issues": [str(error)]}
    except (KeyError, TypeError, ValueError, StopIteration):
        raise InvalidRouteEdit("Dữ liệu kiểm tra của lịch không hợp lệ.") from None
