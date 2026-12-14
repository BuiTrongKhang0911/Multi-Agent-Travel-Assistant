import AsyncStorage from '@react-native-async-storage/async-storage';
import * as Crypto from 'expo-crypto';
import {request} from '../../shared/api/client';
import type {Session} from '../../shared/types/session';
import type {OpenPlan, Plan, RouteEvent} from '../../shared/types/travel';
import legacyPoiIds from '../../shared/types/legacy-poi-ids.json';

export type Trip = {id:string; title:string; created_at:string; plan?:OpenPlan; source_key?:string | null};

const storageKey='saigon.guest.trips.v1';
let pendingGuestWrite=Promise.resolve();

type LegacyPoi = { _id?: string; poi_id?: string };
type LegacyPlan = Omit<Plan, 'days' | 'hotel'> & {
  days: Array<Omit<Plan['days'][number], 'events'> & {
    events: Array<Omit<RouteEvent, '_id'> & LegacyPoi>;
  }>;
  hotel?: (Omit<NonNullable<Plan['hotel']>, '_id'> & LegacyPoi) | null;
};

function upgradeSavedPoi<T extends LegacyPoi>(record: T) {
  const { poi_id, _id, ...rest } = record;
  const id = _id ?? poi_id ?? '';
  return { ...rest, _id: (legacyPoiIds as Record<string, string>)[id] ?? id };
}

function upgradeSavedPlan(plan: LegacyPlan): Plan {
  return {
    ...plan,
    hotel: plan.hotel ? upgradeSavedPoi(plan.hotel) : plan.hotel,
    days: plan.days.map(day => ({ ...day, events: day.events.map(upgradeSavedPoi) })),
  };
}

async function readGuestTrips():Promise<Trip[]>{
  const rows: Array<Omit<Trip, 'plan'> & {
    plan?: LegacyPlan | { plan: LegacyPlan; planning_status?: string };
  }> = JSON.parse(await AsyncStorage.getItem(storageKey)||'[]');
  return rows.map(({plan, ...trip}) => ({
    ...trip,
    plan: plan && ('plan' in plan ? {...plan, plan: upgradeSavedPlan(plan.plan)} : upgradeSavedPlan(plan)),
  }));
}

function updateGuestTrips<T>(mutate:(rows:Trip[])=>T):Promise<T>{
  const write=pendingGuestWrite.then(async()=>{
    const rows=await readGuestTrips();
    const result=mutate(rows);
    await AsyncStorage.setItem(storageKey,JSON.stringify(rows));
    return result;
  });
  pendingGuestWrite=write.then(()=>{},()=>{});
  return write;
}

export async function listTrips(session:Session){
  if(session.token)return (await request<{trips:Trip[]}>('/trips',session)).trips;
  await pendingGuestWrite;
  return readGuestTrips();
}

export async function readTrip(session:Session,trip:Trip){
  return trip.plan?trip:(await request<{trip:Trip}>('/trips/'+trip.id,session)).trip;
}

export async function saveTrip(session:Session,plan:OpenPlan,title:string,tripId?:string,sourceKey?:string){
  if(session.token){
    const result=await request<{trip:Trip}>(tripId?'/trips/'+tripId:'/trips',session,tripId?'PATCH':'POST',
      {title,plan,source_key:sourceKey});
    return result.trip;
  }
  return updateGuestTrips(rows=>{
    if(tripId){
      const trip=rows.find(item=>item.id===tripId);
      if(!trip)throw new Error('Chưa tìm thấy lịch này trên thiết bị.');
      trip.plan=plan;
      return trip;
    }
    const existing=sourceKey&&rows.find(item=>item.source_key===sourceKey);
    if(existing)return existing;
    const trip:Trip={id:Crypto.randomUUID(),title,plan,created_at:new Date().toISOString(),source_key:sourceKey};
    rows.unshift(trip);
    return trip;
  });
}

export async function deleteTrip(session:Session,tripId:string){
  if(session.token){
    await request('/trips/'+tripId,session,'DELETE');
  }else{
    await updateGuestTrips(rows=>{
      const index=rows.findIndex(item=>item.id===tripId);
      if(index>=0)rows.splice(index,1);
    });
  }
}
