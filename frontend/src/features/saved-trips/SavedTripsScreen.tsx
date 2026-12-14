import React, {useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Pressable, ScrollView, Text, View} from 'react-native';
import type {Session} from '../../shared/types/session';
import type {OpenRoute} from '../../shared/types/travel';
import {Button, Heading, Notice, usePalette} from '../../shared/ui/ui';
import {listTrips, readTrip, type Trip} from './saved-trips';

export default function SavedTripsScreen({session,openRoute,onDelete,deletingId}:{
 session:Session;openRoute:(route:OpenRoute)=>void;onDelete:(trip:Trip)=>void;deletingId:string|null;
}){
 const c=usePalette();const [trips,setTrips]=useState<Trip[]>([]),[loading,setLoading]=useState(true),[error,setError]=useState('');
 const [refresh,setRefresh]=useState(0);
 const [openingId,setOpeningId]=useState<string|null>(null);
 const opening=useRef(false);
 useEffect(()=>{let active=true;setLoading(true);setError('');
  listTrips(session).then(rows=>{if(active)setTrips(rows)}).catch(e=>{if(active)setError(e.message)}).finally(()=>{if(active)setLoading(false)});
  return ()=>{active=false};
 },[session,refresh]);
 async function open(t:Trip){
  if(opening.current)return;
  opening.current=true;
  setOpeningId(t.id);
  try{const data=await readTrip(session,t); if(data.plan)openRoute({plan:data.plan,title:data.title,tripId:data.id});}
  catch(e){setError((e as Error).message);}
  finally{opening.current=false;setOpeningId(null);}
 }
 return <ScrollView contentContainerStyle={{padding:20,gap:14}}>
  <Heading>Lịch đã lưu</Heading><Text style={{color:c.muted}}>{session.user?'Lịch trình riêng của '+session.user.email:'Lịch của khách được lưu trên thiết bị này.'}</Text>
  {loading?<ActivityIndicator color={c.accent}/>:error?<><Notice>{error}</Notice><Button label="Tải lại" onPress={()=>setRefresh(v=>v+1)}/></>:trips.length===0?<><Notice>Bạn có thể lưu một lịch sau khi xem các điểm ghé.</Notice><Button label="Khám phá lịch mẫu" secondary onPress={()=>openRoute({draftKey:'demo',title:'Hai ngày ở Sài Gòn'})}/></>:trips.map(t=><View key={t.id} style={{padding:12,borderRadius:16,backgroundColor:c.paper,gap:8}}>
   <Pressable disabled={!!deletingId||!!openingId} accessibilityRole="button" accessibilityLabel={'Mở lịch '+t.title} onPress={()=>open(t)} style={{minHeight:48,justifyContent:'center',gap:6}}>
    <Text style={{color:c.muted}}>{new Date(t.created_at).toLocaleDateString('vi-VN')}</Text>
    <Text style={{color:c.ink,fontSize:18,fontWeight:'700'}}>{t.title}  ↗</Text>
    {openingId===t.id&&<ActivityIndicator accessibilityLabel="Đang mở lịch" color={c.accent}/>}
   </Pressable>
   <Pressable disabled={!!deletingId||!!openingId} accessibilityRole="button" accessibilityLabel={'Xóa lịch '+t.title} onPress={()=>onDelete(t)} style={{alignSelf:'flex-start',minHeight:48,justifyContent:'center',paddingHorizontal:8}}>
    <Text style={{color:c.danger,fontWeight:'700'}}>{deletingId===t.id?'Đang xóa…':'Xóa lịch'}</Text>
   </Pressable>
  </View>)}
 </ScrollView>
}
