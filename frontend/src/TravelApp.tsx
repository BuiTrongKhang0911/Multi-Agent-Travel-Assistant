import React, {useCallback, useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Alert, BackHandler, Pressable, Text, View} from 'react-native';
import {SafeAreaView} from 'react-native-safe-area-context';
import AccountScreen from './features/account/AccountScreen';
import {loadSession} from './features/account/session-storage';
import ChatScreen from './features/chat/ChatScreen';
import RouteScreen from './features/itinerary/RouteScreen';
import SavedTripsScreen from './features/saved-trips/SavedTripsScreen';
import {deleteTrip, listTrips, readTrip, saveTrip} from './features/saved-trips/saved-trips';
import {API} from './shared/api/client';
import type {Session} from './shared/types/session';
import type {OpenRoute} from './shared/types/travel';
import {Button, Notice, usePalette} from './shared/ui/ui';

export default function TravelApp(){
 const c=usePalette();
 const [session,setSession]=useState<Session|null>(null);
 const [error,setError]=useState('');
 const initialize=useCallback(()=>{setError('');loadSession().then(setSession).catch(()=>setError('Chưa mở được phiên trên thiết bị.'));},[]);
 useEffect(initialize,[initialize]);
 return <SafeAreaView style={{flex:1,backgroundColor:c.bg}}>
   {session?<Workspace key={session.user?.id ?? 'guest'} session={session} onSession={setSession}/>:
   <View style={{flex:1,justifyContent:'center',padding:24,gap:10}}>{error?<><Notice>{error}</Notice><Button label="Thử lại" onPress={initialize}/></>:<ActivityIndicator color={c.accent}/>}</View>}
 </SafeAreaView>
}

function Workspace({session,onSession}:{session:Session;onSession:(s:Session)=>void}){
 const c=usePalette();
 const [tab,setTab]=useState<'chat'|'saved'>('chat');
 const [account,setAccount]=useState(false);
 const [route,setRoute]=useState<OpenRoute|null>(null);
 const [drafts,setDrafts]=useState<Record<string,OpenRoute>>({});
 const [tripRevision,setTripRevision]=useState(0);
 const [deletingId,setDeletingId]=useState<string|null>(null);
 const deletionInProgress=useRef(false);
 const back=useCallback(()=>{
   if(account){setAccount(false);return true}
   if(route){setRoute(null);return true}
   if(tab==='saved'){setTab('chat');return true}
   return false;
 },[account,route,tab]);
 useEffect(()=>{const sub=BackHandler.addEventListener('hardwareBackPress',back);return ()=>sub.remove()},[back]);
 function openRoute(next:OpenRoute){
   const draft=next.draftKey?drafts[next.draftKey]:undefined;
   const target=next.tripId?next:(draft??next);
   if(next.tripId||!target.draftKey){setRoute(target);return;}
   const pending={...target,checkingSaved:true};
   setRoute(pending);
   listTrips(session).then(rows=>{
     const trip=rows.find(item=>item.id===target.tripId||item.source_key===target.draftKey);
     return trip?readTrip(session,trip):null;
   }).then(trip=>{
     setRoute(current=>current===pending
       ?{...target,plan:trip?.plan??target.plan,tripId:trip?.id,checkingSaved:false}:current);
   }).catch(()=>setRoute(current=>current===pending?target:current));
 }
 function updateRoute(original:OpenRoute,next:OpenRoute){
   setDrafts(current=>{
     const updated={...current};
     for(const [key,draft] of Object.entries(current)){
       if(next.tripId&&draft.tripId===next.tripId)updated[key]={...draft,plan:next.plan};
     }
     if(next.draftKey)updated[next.draftKey]=next;
     return updated;
   });
   setRoute(current=>current===original?next:current);
 }
 function confirmDeletion(trip:{id:string;title:string}){
   if(deletionInProgress.current)return;
   Alert.alert('Xóa lịch đã lưu?',trip.title,[
     {text:'Giữ lại',style:'cancel'},
     {text:'Xóa lịch',style:'destructive',onPress:async()=>{
       if(deletionInProgress.current)return;
       deletionInProgress.current=true;
       setDeletingId(trip.id);
       try{
         await deleteTrip(session,trip.id);
         setDrafts(current=>Object.fromEntries(Object.entries(current).filter(([,draft])=>draft.tripId!==trip.id)));
         setRoute(current=>current?.tripId===trip.id?null:current);
         setTripRevision(n=>n+1);
         setTab('saved');
       }catch(cause){
         Alert.alert('Chưa xóa được lịch',cause instanceof Error?cause.message:'Vui lòng thử lại.');
       }finally{
         deletionInProgress.current=false;
         setDeletingId(null);
       }
     }},
   ]);
 }
 const showMain=!account && !route;
 return <View style={{flex:1}}>
   <View style={{display:showMain?'flex':'none',flex:1}}>
    <View style={{flexDirection:'row',alignItems:'center',justifyContent:'space-between',paddingHorizontal:20,minHeight:60,borderBottomWidth:1,borderColor:c.line}}>
     <Text style={{color:c.ink,fontSize:19,fontWeight:'800',letterSpacing:-.5}}>Dạo Sài Gòn</Text>
     <Pressable onPress={()=>setAccount(true)} accessibilityRole="button" accessibilityLabel="Mở tài khoản" style={{minHeight:48,justifyContent:'center'}}>
       <Text style={{color:c.accent,fontWeight:'700'}}>{session.user?'Hồ sơ cá nhân':'Tài khoản'}  ↗</Text>
     </Pressable>
    </View>
    <View style={{display:tab==='chat'?'flex':'none',flex:1}}><ChatScreen session={session} openRoute={openRoute}/></View>
    {tab==='saved'&&<SavedTripsScreen key={tripRevision} session={session} openRoute={openRoute}
      onDelete={confirmDeletion} deletingId={deletingId}/>}
    <View style={{flexDirection:'row',backgroundColor:c.paper,borderTopWidth:1,borderColor:c.line}}>
     {([['chat','Hỏi đáp'],['saved','Lịch đã lưu']] as const).map(([value,label])=><Pressable key={value} accessibilityRole="tab" accessibilityState={{selected:tab===value}} onPress={()=>setTab(value)} style={{flex:1,alignItems:'center',justifyContent:'center',minHeight:54,borderTopWidth:3,borderColor:tab===value?c.accent:'transparent'}}><Text style={{fontWeight:tab===value?'700':'400',color:tab===value?c.accent:c.muted}}>{label}</Text></Pressable>)}
    </View>
   </View>
   {account&&<AccountScreen session={session} onSession={onSession} onBack={()=>setAccount(false)}/>}
   {route&&!account&&<RouteScreen apiBase={API} plan={route.plan} title={route.title} onBack={()=>setRoute(null)} saved={!!route.tripId}
     checkingSaved={route.checkingSaved} deleting={deletingId===route.tripId}
     onDelete={route.tripId?()=>confirmDeletion({id:route.tripId!,title:route.title}):undefined}
     onSave={async(plan,title)=>{
       const trip=await saveTrip(session,plan,title,route.tripId,route.draftKey);
       updateRoute(route,{...route,plan:trip.plan??plan,tripId:trip.id});
       setTripRevision(n=>n+1);
     }}
     onReplace={async plan=>{
       if(route.tripId){
         await saveTrip(session,plan,route.title,route.tripId);
         setTripRevision(n=>n+1);
       }
       updateRoute(route,{...route,plan});
     }}/>}
 </View>
}
