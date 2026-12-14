import React, {useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Keyboard, Modal, Pressable, ScrollView, Text, type TextInput, View} from 'react-native';
import {SafeAreaView} from 'react-native-safe-area-context';
import type {Day, Plan, RouteEvent} from '../../shared/types/travel';
import {Button, Field, Heading, Notice, usePalette} from '../../shared/ui/ui';
import {PlaceMap} from '../../shared/ui/PlaceMap';
import {clock, distance, money} from './compare';
import {requestReplacement, type ReplacementOption, type ReplacementPreview} from './itinerary-api';

type Props = {
 plan:Plan; day:Day; stop:RouteEvent; apiBase:string;
 onApply:(plan:Plan)=>Promise<void>; onClose:()=>void;
};

export default function ReplacementModal({plan,day,stop,apiBase,onApply,onClose}:Props) {
 const c=usePalette();
 const [query,setQuery]=useState('');
 const [options,setOptions]=useState<ReplacementOption[]|null>(null);
 const [choice,setChoice]=useState<ReplacementOption>();
 const [proposal,setProposal]=useState<ReplacementPreview>();
 const [error,setError]=useState('');
 const [pending,setPending]=useState<'search'|'preview'|'apply'>();
 const abort=useRef<AbortController|null>(null);
 const applying=useRef(false);
 const input=useRef<TextInput>(null);
 const scroll=useRef<ScrollView>(null);
 useEffect(()=>()=>abort.current?.abort(),[]);

 async function call<T>(action:'options'|'preview',values:object):Promise<T>{
   abort.current?.abort();
   const controller=new AbortController();
   abort.current=controller;
   const timer=setTimeout(()=>controller.abort(),20000);
   try{
     return await requestReplacement<T>(apiBase, action, {
       plan, day: day.day, _id: stop._id, ...values,
     }, controller.signal);
   }finally{clearTimeout(timer);}
 }
 function focusSearch(){
   if(input.current?.isFocused()&&!Keyboard.isVisible()) input.current.blur();
   requestAnimationFrame(()=>input.current?.focus());
 }
 function submit(text:string){
   if(pending)return;
   if(!text.trim())return focusSearch();
   void search(text.trim());
 }
 async function search(text:string){
   Keyboard.dismiss();
   setPending('search');setOptions(null);setError('');setProposal(undefined);setChoice(undefined);
   try{setOptions((await call<{options:ReplacementOption[]}>('options',{query:text})).options);}
   catch(cause){setError(message(cause));}
   finally{setPending(undefined);}
 }
 async function preview(option:ReplacementOption){
   setPending('preview');setChoice(option);setError('');setProposal(undefined);
   try{
     setProposal(await call<ReplacementPreview>('preview',{replacement_id:option._id}));
     scroll.current?.scrollTo({y:0,animated:false});
   }catch(cause){setError(message(cause));}
   finally{setPending(undefined);}
 }
 async function apply(){
   if(!proposal?.can_apply||applying.current)return;
   applying.current=true;setPending('apply');setError('');
   try{await onApply(proposal.plan);onClose();}
   catch(cause){setError(message(cause));}
   finally{applying.current=false;setPending(undefined);}
 }
 function close(){if(!applying.current)onClose();}
 const alternatives=choice&&proposal;
 return <Modal onShow={focusSearch} animationType="slide" onRequestClose={close} presentationStyle="fullScreen">
   <SafeAreaView style={{flex:1,backgroundColor:c.bg}}>
     <View style={{paddingHorizontal:20,paddingTop:8}}><Button secondary label="Quay lại lịch" onPress={close} disabled={pending==='apply'}/></View>
     <ScrollView ref={scroll} automaticallyAdjustKeyboardInsets keyboardShouldPersistTaps="handled" contentContainerStyle={{padding:20,gap:14}}>
       <Heading>{alternatives?'Xem trước lịch mới':'Đổi địa điểm'}</Heading>
       <Text style={{color:c.ink,fontSize:16}}>Ngày {day.day} · {stop.name}</Text>
       <Text style={{color:c.muted}}>Các điểm còn lại giữ nguyên thứ tự. Giờ ghé có thể thay đổi.</Text>
       {!!error&&<Text accessibilityRole="alert" style={{color:c.danger}}>{error}</Text>}
       {alternatives&&<Text style={{color:c.ink,fontSize:18,fontWeight:'700'}}>Thay bằng {choice.name}</Text>}
       {proposal?.can_apply&&<>
         <PlaceMap places={proposal.places} plannerLine={proposal.old_line} manualLine={proposal.new_line}/>
         <Text style={{color:c.muted}}>Nét liền · Lịch cũ  /  Nét đứt · Lịch mới</Text>
         <View style={{backgroundColor:c.paper,padding:14,borderRadius:12,gap:10}}>
           <Text style={{color:c.ink}}>Di chuyển · {proposal.old.minutes} → {proposal.new.minutes} phút</Text>
           <Text style={{color:c.ink}}>Quãng đường · {distance(proposal.old.km)} → {distance(proposal.new.km)}</Text>
           <Text style={{color:c.ink}}>Tổng chi phí ước tính · {proposal.old_cost==null?'Chưa có':money(proposal.old_cost)} → {proposal.new_cost==null?'Chưa tính được':money(proposal.new_cost)}</Text>
         </View>
         <Heading>Giờ ghé</Heading>
         {proposal.plan.days.find(item=>item.day===day.day)?.events.map((event,index)=>{
           const old=day.events[index];
           return <View key={event._id} style={{paddingVertical:8,borderBottomWidth:1,borderColor:c.line,gap:5}}>
             <Text style={{color:c.ink,fontWeight:'600'}}>{event.name}</Text>
             <Text style={{color:c.muted}}>{old.start!==event.start||old.end!==event.end
               ?clock(old.start)+'–'+clock(old.end)+' → ':''}{clock(event.start)}–{clock(event.end)}</Text>
           </View>;
         })}
         {proposal.warnings.map(warning=><Notice key={warning}>{warning}</Notice>)}
         <Button label={pending==='apply'?'Đang áp dụng…':'Áp dụng thay đổi'} disabled={!!pending} onPress={apply}/>
       </>}
       {proposal?.can_apply===false&&<>
         <Text accessibilityRole="header" style={{color:c.danger,fontWeight:'700'}}>Chưa xếp được điểm này</Text>
         {proposal.issues.map(issue=><Notice key={issue}>{issue}</Notice>)}
       </>}
       {alternatives?<Button secondary label="Chọn địa điểm khác" disabled={!!pending}
         onPress={()=>{setProposal(undefined);setChoice(undefined);setError('');}}/>:<>
         <Field ref={input} label="Tên địa điểm mới" value={query} maxLength={160}
           onChangeText={text=>{setQuery(text);setOptions(null);setError('');}}
           autoCorrect={false} showSoftInputOnFocus
           placeholder="Ví dụ Bưu điện Trung tâm Sài Gòn" returnKeyType="search"
           editable={!pending} onSubmitEditing={event=>submit(event.nativeEvent.text)}/>
         <View style={{gap:8}}>
           <Button label="Tìm địa điểm" disabled={!!pending} onPress={()=>submit(query)}/>
           <Button secondary label="Gợi ý điểm thay thế" disabled={!!pending} onPress={()=>search('')}/>
         </View>
         {pending==='search'&&<ActivityIndicator accessibilityLabel="Đang tìm điểm thay thế" color={c.accent}/>}
         {pending==='preview'&&<Notice>Đang kiểm tra {choice?.name} trong lịch…</Notice>}
         {options?.length===0&&<Notice>Chưa tìm được điểm thay thế. Bạn có thể thử tên khác.</Notice>}
         {options?.map(option=><Pressable key={option._id} accessibilityRole="button" disabled={!!pending}
           accessibilityState={{disabled:!!pending}} onPress={()=>preview(option)}
           style={{paddingVertical:12,minHeight:48,borderBottomWidth:1,borderColor:c.line,gap:4}}>
           <Text style={{color:c.ink,fontSize:16,fontWeight:'600'}}>{option.name}</Text>
           {!!option.address&&<Text style={{color:c.muted}}>{option.address}</Text>}
         </Pressable>)}
       </>}
     </ScrollView>
   </SafeAreaView>
 </Modal>;
}

function message(cause:unknown){
 return cause instanceof Error && !['AbortError','TypeError'].includes(cause.name)
   ?cause.message:'Chưa kết nối được máy chủ. Vui lòng thử lại.';
}
