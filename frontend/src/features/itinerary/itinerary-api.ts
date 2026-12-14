import type { Coordinate, MapPlace } from '../../shared/types/map';
import type { Plan } from '../../shared/types/travel';
import type { Context } from './compare';

export type ReplacementOption = { _id: string; name: string; address?: string };
type Metrics = { minutes: number; km: number };
export type ReplacementPreview =
  | { can_apply: false; issues: string[] }
  | {
      can_apply: true;
      plan: Plan;
      warnings: string[];
      old: Metrics;
      new: Metrics;
      old_cost: number | null;
      new_cost: number | null;
      places: MapPlace[];
      old_line: Coordinate[];
      new_line: Coordinate[];
    };

function routeRequest(api: string, path: string, body: object, signal: AbortSignal) {
  return fetch(api.replace(/\/$/, '') + '/routes/' + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  });
}

async function postRoute<T>(api: string, path: string, body: object, signal: AbortSignal): Promise<T> {
  const response = await routeRequest(api, path, body, signal);
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

export function getRouteContext(api: string, ids: string[], weekday: string, signal: AbortSignal) {
  return postRoute<Context>(api, 'context', { ids, weekday }, signal);
}

export async function getRouteGeometry(api: string, ids: string[], signal: AbortSignal) {
  return (await postRoute<{ coordinates: Coordinate[] }>(api, 'geometry', { ids }, signal)).coordinates;
}

export async function requestReplacement<T>(
  api: string, action: 'options' | 'preview', body: object, signal: AbortSignal,
): Promise<T> {
  if (!api) throw new Error('Cần kết nối máy chủ để đổi địa điểm.');
  const response = await routeRequest(api, 'replacements/' + action, body, signal);
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(typeof data?.detail === 'string' ? data.detail : 'Máy chủ chưa xử lý được yêu cầu.');
  }
  return response.json();
}
