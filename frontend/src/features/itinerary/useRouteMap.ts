import { useEffect, useRef, useState } from 'react';
import type { Coordinate } from '../../shared/types/map';
import type { Day } from '../../shared/types/travel';
import type { Context } from './compare';
import sample from './demo.json';
import { getRouteContext, getRouteGeometry } from './itinerary-api';

export type RouteMode = 'plan' | 'manual' | 'edit' | 'compare';

export function useRouteMap(api: string, day: Day, depot: string | undefined, order: number[], mode: RouteMode, isDemo: boolean) {
  const [context, setContext] = useState<Context>();
  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [retry, setRetry] = useState(0);
  const [roads, setRoads] = useState<{ key: string; planned: Coordinate[]; manual?: Coordinate[] }>();
  const [roadState, setRoadState] = useState<'idle' | 'loading' | 'error'>('idle');
  const controller = useRef<AbortController | null>(null);
  const dayNumber = day.day;
  const weekday = day.weekday;
  const originalIds = day.events.map(event => event._id);
  const idKey = JSON.stringify([...new Set(depot ? [depot, ...originalIds] : originalIds)]);

  useEffect(() => {
    const ids: string[] = JSON.parse(idKey);
    const demoContext = isDemo ? (sample.context as Record<string, Context>)[dayNumber] : undefined;
    if (demoContext && ids.length === demoContext.places.length && ids.every(id => demoContext.places.some(p => p._id === id))) {
      setContext(demoContext);
      setLoadState('ready');
      return;
    }
    if (!ids.length) {
      setContext(undefined);
      setLoadState('ready');
      return;
    }

    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 10000);
    let current = true;
    setContext(undefined);
    setLoadState('loading');
    getRouteContext(api, ids, weekday, abort.signal)
      .then(data => {
        if (!current) return;
        setContext(data);
        setLoadState('ready');
      })
      .catch(() => { if (current) setLoadState('error'); })
      .finally(() => clearTimeout(timer));
    return () => {
      current = false;
      clearTimeout(timer);
      abort.abort();
    };
  }, [api, idKey, weekday, dayNumber, isDemo, retry]);

  const withDepot = (route: string[]) => depot && route.length ? [depot, ...route, depot] : route;
  const plannerPath = withDepot(originalIds);
  const manualPath = withDepot(order.map(index => day.events[index]._id));
  const key = JSON.stringify([plannerPath, mode === 'plan' ? null : manualPath, mode]);

  useEffect(() => {
    setRoadState('idle');
    return () => {
      controller.current?.abort();
      controller.current = null;
    };
  }, [api, key]);

  async function loadRoads() {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    const timeout = setTimeout(() => abort.abort(), 18000);
    setRoadState('loading');

    async function loadGeometry(ids: string[]) {
      try {
        return await getRouteGeometry(api, ids, abort.signal);
      } catch (cause) {
        if (!(cause instanceof Error) || cause.message !== '429' || abort.signal.aborted) throw cause;
        await new Promise(resolve => setTimeout(resolve, 1100));
        return getRouteGeometry(api, ids, abort.signal);
      }
    }

    try {
      const planned = mode === 'edit' || mode === 'manual' ? [] : await loadGeometry(plannerPath);
      let manual: Coordinate[] | undefined;
      if (mode !== 'plan') {
        const samePath = mode === 'compare' && JSON.stringify(plannerPath) === JSON.stringify(manualPath);
        manual = samePath ? planned : await loadGeometry(manualPath);
      }
      if (!abort.signal.aborted) {
        setRoads({ key, planned, manual });
        setRoadState('idle');
      }
    } catch {
      if (controller.current === abort) setRoadState('error');
    } finally {
      clearTimeout(timeout);
    }
  }

  return {
    context, loadState, roadState, loadRoads, plannerPath, manualPath,
    street: roads?.key === key ? roads : undefined,
    retryContext: () => setRetry(value => value + 1),
  };
}
