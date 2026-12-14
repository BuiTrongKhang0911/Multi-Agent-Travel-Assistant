import type { MapPlace } from '../../shared/types/map';
import type { Day, Plan } from '../../shared/types/travel';

export type Context = {
  places: (MapPlace & {address?: string; hours: number[][]; hoursKnown: boolean})[];
  matrix: number[][][]; accessMinutes: number; meals: Record<string, number[]>; estimated: boolean;
};
export const clock = (minutes: number) => {
  const value = Math.max(0, Math.round(minutes));
  return String(Math.floor(value / 60) % 24).padStart(2, '0') + 'h' + String(value % 60).padStart(2, '0')
    + (value >= 1440 ? ' (hôm sau)' : '');
};
export const distance = (km: number) => km.toLocaleString('vi-VN', {maximumFractionDigits: 2}) + ' km';
export const money = (vnd: number) => Math.round(vnd).toLocaleString('vi-VN') + ' ₫';
export const eventLabel: Record<string, string> = {
  sight: 'Tham quan', breakfast: 'Ăn sáng', lunch: 'Ăn trưa', dinner: 'Ăn tối',
};
export function validOrder(order: number[] | undefined, size: number): order is number[] {
  return !!order && order.length === size && new Set(order).size === size &&
    order.every(i => Number.isInteger(i) && i >= 0 && i < size);
}

export function orderForDay(day: Day, orders: Plan['manualOrders']) {
  const order = orders?.[day.day];
  return validOrder(order, day.events.length) ? order : day.events.map((_, index) => index);
}

export function evaluateOrder(day: Day, order: number[], depot: string | undefined, context: Context, usePlannerTimes: boolean) {
  const poimap = new Map(context.places.map((p, i) => [p._id, i]));
  const leg = (a?: string, b?: string) => a && b ? context.matrix[poimap.get(a)!][poimap.get(b)!] : [0, 0];
  let cursor = day.leave, previous = depot, minutes = 0, km = 0, waiting = 0;
  const warnings: string[] = [];
  const unknown: string[] = [];
  const visits = order.map(index => {
    const e = day.events[index];
    const poi = context.places[poimap.get(e._id)!];
    const [travel, distanceKm] = leg(previous, e._id);
    minutes += travel;
    km += distanceKm;
    const arrival = cursor + travel + (e.kind === 'sight' ? context.accessMinutes : 0);
    const meal = context.meals[e.kind];
    let earliest = Math.max(arrival, meal?.[0] ?? 0);
    let latest = meal?.[1] ?? Infinity;
    for (const kind of e.onsite_meals ?? []) {
      const [lo, hi, duration] = context.meals[kind];
      earliest = Math.max(earliest, lo + duration - e.duration);
      latest = Math.min(latest, hi);
    }
    const starts = poi.hours.map(([a,b]) => ({start: Math.max(earliest, a), end: b}));
    const fitting = starts.find(slot => slot.start <= latest && slot.start + e.duration <= slot.end);
    const start = usePlannerTimes ? e.start : fitting?.start ?? earliest;
    const end = start + e.duration;
    waiting += Math.max(0, start - arrival);
    if (!poi.hoursKnown) unknown.push(poi.name + ' · Giờ mở cửa cần xác nhận');
    else if (!poi.hours.some(([a,b]) => a <= start && end <= b))
      warnings.push(poi.name + ' · Lượt ghé ' + clock(start) + '–' + clock(end) + ' nằm ngoài giờ mở cửa');
    if (meal && (start < meal[0] || start > meal[1]))
      warnings.push(poi.name + ' · ' + eventLabel[e.kind] + ' lúc ' + clock(start) + ' ngoài khung bữa');
    for (const kind of e.onsite_meals ?? []) {
      const [lo, hi, dur] = context.meals[kind];
      if (start > hi || end < lo + dur || e.duration < dur + 30)
        warnings.push(poi.name + ' · Không đủ khung giờ cho ' + eventLabel[kind].toLowerCase() + ' tại điểm');
    }
    previous = e._id;
    cursor = end;
    return {index, start, end, minutes: travel, km: distanceKm};
  });
  const [backMinutes, backKm] = leg(previous, depot);
  const returned = cursor + backMinutes;
  if (day.window_end != null && returned > day.window_end)
    warnings.push('Về lúc ' + clock(returned) + ', trễ ' + (returned - day.window_end) + ' phút');
  return {minutes: minutes + backMinutes, km: km + backKm, returned, waiting, warnings, unknown, visits};
}
