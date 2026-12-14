export type RouteEvent = {
  _id: string; name: string; kind: string; start: number; end: number; duration: number;
  latitude?: number; longitude?: number; address?: string;
  travel_minutes: number; travel_km: number; cost_vnd?: number | null; onsite_cost_vnd?: number | null; onsite_meals?: string[];
};
export type Day = {
  day: number; weekday: string; leave: number; return: number; return_travel_minutes: number;
  events: RouteEvent[]; window_end?: number;
};
export type Plan = {
  days: Day[]; hotel?: {_id: string; name: string; latitude?: number; longitude?: number} | null;
  costs?: {total?: number};
  planning_status?: string; status?: string; source?: string; manualOrders?: Record<string, number[]>;
  edited?: boolean; revision_context?: object | null;
  check?: {hard_passed?: number; hard_total?: number; environment_errors?: string[];
    requirements?: {source_text?: string; status: string; evidence?: string}[]} | null;
};

export type OpenPlan = Plan | { plan: Plan; planning_status?: string };
export type OpenRoute = {
  plan?: OpenPlan;
  title: string;
  draftKey?: string;
  tripId?: string;
  checkingSaved?: boolean;
};
