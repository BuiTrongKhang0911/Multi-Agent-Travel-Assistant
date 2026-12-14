import React, {useRef, useState} from 'react';
import {ActivityIndicator, Alert, ImageBackground, Keyboard, Pressable, ScrollView, Text, TextInput, View} from 'react-native';
import type {Session} from '../../shared/types/session';
import type {OpenRoute} from '../../shared/types/travel';
import {Button, Heading, Notice, usePalette} from '../../shared/ui/ui';
import {PlaceMap} from '../../shared/ui/PlaceMap';
import type {Conversation, Job, Place, Task} from './chat-api';
import ConversationHistory from './ConversationHistory';
import {useChat} from './useChat';

const examples=[
 {title:'Tìm chỗ ăn',query:'Gợi ý 3 quán ăn ở Quận 1, giá dưới 150.000 đồng mỗi món.'},
 {title:'Tra địa điểm',query:'Bưu điện Trung tâm Sài Gòn có gì đáng xem?'},
 {title:'Lên lịch',query:'Lên lịch 1 ngày ở TP.HCM cho 2 người lớn, ghé Dinh Độc Lập và ăn trưa món Việt.'},
];
type Props={session:Session;openRoute:(r:OpenRoute)=>void};
const plain=(s:string)=>s.replace(/^#{1,6}\s+/gm,'').replace(/\*\*/g,'').replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g,'$1')
 .replace(/^(- )Giá tham khảo dùng để lọc:? +/gm,'$1Giá tham khảo: ')
 .replace(/^(- )Reference price used for filtering:? +/gm,'$1Reference price: ');
const groups:Record<string,string>={recommendation:'Gợi ý địa điểm',tour_guide:'Tra cứu địa điểm',planning:'Lịch trình'};
function isPoint<T extends Place>(p:T):p is T & {latitude:number;longitude:number}{
 return typeof p.latitude==='number' && Number.isFinite(p.latitude) && typeof p.longitude==='number' && Number.isFinite(p.longitude);
}

function TaskResult({task,draftKey,openRoute,pick,disabled}:{task:Task;draftKey:string;openRoute:Props['openRoute'];pick:(p:Place)=>void;disabled:boolean}){
 const c=usePalette();const [expanded,setExpanded]=useState(false),[selected,setSelected]=useState('');
 const answer=plain(task.answer||''), plan=task.plan;
 const places=task.places||[];
 const dayStops=plan?.days[0]?.events||[];
 const dayPoints=dayStops.filter(isPoint);
 const points=plan?dayPoints:places.filter(isPoint);
 const place=[...places,...dayStops].find(p=>p._id===selected);
 const line=dayPoints.length===dayStops.length?dayPoints.map(p=>[p.longitude,p.latitude] as [number,number]):undefined;
 const togglePlace=(id:string)=>setSelected(current=>current===id?'':id);
 return <View style={{backgroundColor:c.paper,borderRadius:18,padding:16,gap:10}}>
  <Text style={{fontSize:18,fontWeight:'700',color:c.ink}}>{groups[task.agent]||'Kết quả'}</Text>
  {['queued','running'].includes(task.status)&&<Text style={{color:c.muted}}>{task.status==='running'?'Đang xử lý…':'Đang chờ…'}</Text>}
  {!!answer&&<><Text selectable style={{color:c.ink,fontSize:15,lineHeight:23}} numberOfLines={expanded?undefined:7}>{answer}</Text>
   {answer.length>230&&<Button secondary label={expanded?'Thu gọn':'Đọc đầy đủ'} onPress={()=>setExpanded(x=>!x)}/>}</>}
  {task.choices?.map(p=><Button secondary disabled={disabled} key={(p.clarification_id||'')+p._id} label={[p.name,p.address].filter(Boolean).join(' · ')} onPress={()=>pick(p)}/>)}
  {points.length>0&&<PlaceMap places={points} selectedId={selected} onSelect={togglePlace} plannerLine={line}/>}
  {dayPoints.length>0&&<Text style={{color:c.muted}}>Ngày 1 · Thứ tự ghé điểm</Text>}
  {places.map(p=><Pressable key={p._id} accessibilityRole="button" accessibilityState={{expanded:p._id===selected}} onPress={()=>togglePlace(p._id)} style={{minHeight:48,justifyContent:'center',borderBottomWidth:1,borderColor:c.line}}>
    <Text style={{color:c.ink,fontWeight:p._id===selected?'700':'500'}}>{p.name}</Text><Text style={{color:c.muted,fontSize:13}}>{p.address}</Text></Pressable>)}
  {place&&<View style={{backgroundColor:c.soft,borderRadius:10,padding:12,gap:8}}>
   <View style={{flexDirection:'row',alignItems:'center',justifyContent:'space-between',flexWrap:'wrap',gap:8}}>
    <Text style={{flexShrink:1,color:c.ink,fontSize:15,fontWeight:'700'}}>{place.name}</Text>
    <Pressable accessibilityRole="button" accessibilityLabel="Thu gọn địa điểm" onPress={()=>setSelected('')} style={{minHeight:48,justifyContent:'center',paddingHorizontal:8}}>
     <Text style={{color:c.accent,fontWeight:'700'}}>Thu gọn</Text>
    </Pressable>
   </View>
   {!!place.address&&<Text style={{color:c.muted,fontSize:15}}>{place.address}</Text>}
   {'description' in place&&!!place.description&&<Text selectable style={{color:c.ink,fontSize:15}}>{place.description}</Text>}
  </View>}
  {plan&&<Button label="Xem lịch trên bản đồ" onPress={()=>openRoute({draftKey,title:'Lịch trình TP.HCM',plan:{plan,planning_status:task.planning_status}})}/>}
 </View>
}

function PreviousTurn({item,openRoute}:{item:Job;openRoute:Props['openRoute']}){
 const c=usePalette();
 const [expanded,setExpanded]=useState(false);
 const answer=plain(item.answer||item.tasks.map(task=>task.answer).filter(Boolean).join('\n\n')||item.error||'');
 const plans=item.tasks.filter(task=>task.plan);
 return <View style={{borderLeftWidth:2,borderColor:c.line,paddingLeft:12,gap:6}}>
  <Pressable accessibilityRole="button" accessibilityLabel={'Đọc lại: '+item.query} accessibilityState={{expanded}}
    onPress={()=>setExpanded(value=>!value)} style={{minHeight:48,justifyContent:'center',gap:4}}>
   <Text style={{fontWeight:'700',color:c.ink}} numberOfLines={expanded?undefined:2}>{item.query}</Text>
   {!expanded&&!!answer&&<Text style={{color:c.muted}} numberOfLines={2}>{answer}</Text>}
   <Text style={{color:c.accent,fontWeight:'600'}}>{expanded?'Thu gọn':'Đọc lại'}</Text>
  </Pressable>
  {expanded&&!!answer&&<Text selectable style={{color:c.ink,lineHeight:22}}>{answer}</Text>}
  {expanded&&plans.map(task=><Button key={task.id} secondary label="Xem lịch trên bản đồ"
    onPress={()=>openRoute({draftKey:item.id+task.id,title:'Lịch trình TP.HCM',plan:{plan:task.plan!,planning_status:task.planning_status}})}/>)}
 </View>;
}

export default function ChatScreen({session,openRoute}:Props){
 const c=usePalette();
 const chat=useChat(session);
 const {query,setQuery,job,history,conversation,resume,waiting,busy,savingChat,error,saveError,point,gpsBusy}=chat;
 const input=useRef<TextInput>(null),scroll=useRef<ScrollView>(null);
 const [showHistory,setShowHistory]=useState(false);

 async function send(text=query,selectedPlace?:Place){
  if(!chat.canSwitch()||!text.trim())return;
  Keyboard.dismiss();
  if(await chat.send(text,selectedPlace))scroll.current?.scrollToEnd({animated:true});
 }
 function openChat(saved:Conversation){
  chat.openChat(saved);
  setShowHistory(false);
  requestAnimationFrame(()=>scroll.current?.scrollToEnd({animated:false}));
 }
 function scrollToStart(){
  scroll.current?.scrollTo({y:0,animated:false});
 }
 function fresh(){
  chat.startNewChat();
  scrollToStart();
 }
 const switchWarning=query.trim()?'Tin nhắn đang soạn sẽ bị bỏ.':job&&!conversation?'Cuộc chat đang mở chưa được lưu. Bạn có thể lưu trước khi chuyển.':undefined;
 function startFresh(){
  if(!chat.canSwitch())return;
  if(switchWarning)Alert.alert('Bắt đầu cuộc chat mới?',switchWarning,[
   {text:'Ở lại',style:'cancel'},{text:'Cuộc chat mới',onPress:fresh},
  ]);
  else fresh();
 }
 const messageError=error&&<><Notice>{error}</Notice>{!!resume&&<Button secondary label="Kết nối lại" onPress={chat.reconnect}/>}</>;
 return <>
  {!!session.user&&<View style={{gap:8,paddingHorizontal:18,paddingVertical:8,borderBottomWidth:1,borderColor:c.line}}>
   <View style={{flexDirection:'row',gap:8,flexWrap:'wrap'}}>
    <Button secondary label="Lịch sử chat" disabled={busy} onPress={()=>{Keyboard.dismiss();setShowHistory(true);}}/>
    {job&&!waiting&&!conversation&&<Button secondary label={savingChat?'Đang lưu…':'Lưu cuộc chat'} disabled={busy} onPress={chat.saveChat}/>}
    {job&&!waiting&&<Button secondary label="Cuộc chat mới" disabled={busy} onPress={startFresh}/>}
   </View>
   {conversation&&<Text accessibilityLiveRegion="polite" style={{color:c.muted}} numberOfLines={2}>Đã lưu · {conversation.title}</Text>}
   {!!saveError&&<Notice>{saveError}</Notice>}
  </View>}
 <ScrollView ref={scroll} style={{flex:1}} keyboardShouldPersistTaps="handled" contentContainerStyle={{padding:18,paddingBottom:28,gap:16}}>
  {!waiting&&messageError}
  {!job&&<><Pressable accessibilityRole="button" accessibilityLabel="Mở lịch mẫu hai ngày ở Sài Gòn" onPress={()=>openRoute({draftKey:'demo',title:'Hai ngày ở Sài Gòn'})}>
   <ImageBackground source={require('../../../assets/saigon-post-office.jpg')} accessibilityIgnoresInvertColors style={{height:210,justifyContent:'flex-end',backgroundColor:c.hero,borderRadius:20,overflow:'hidden'}}>
    <View style={{backgroundColor:'rgba(8,37,31,0.86)',paddingHorizontal:18,paddingVertical:13,flexDirection:'row',alignItems:'center',justifyContent:'space-between',gap:8}}>
    <View style={{flex:1,gap:3}}><Text style={{color:'#D3EBDD',fontSize:13}}>Lịch trình mẫu · 2 ngày</Text><Text style={{color:'#FFFFFF',fontWeight:'700',fontSize:24}}>Một vòng Sài Gòn</Text></View><Text style={{color:'white',fontSize:25}}>↗</Text></View>
   </ImageBackground></Pressable>
   <Heading>Bạn muốn đi đâu?</Heading>
   <View style={{flexDirection:'row',flexWrap:'wrap',gap:8}}>{examples.map(example=><Button secondary key={example.title} label={example.title} onPress={()=>{setQuery(example.query);input.current?.focus()}}/>)}</View>
  </>}
  {history.map(item=><PreviousTurn key={item.id} item={item} openRoute={openRoute}/>)}
  {job&&<><Text selectable style={{alignSelf:'flex-end',padding:14,borderRadius:14,backgroundColor:c.soft,color:c.ink,fontSize:16}}>{job.query}</Text>
    {waiting&&<View style={{gap:8,flexDirection:'row',alignItems:'center'}}><ActivityIndicator color={c.accent}/><Text accessibilityLiveRegion="polite" style={{color:c.muted}}>{job.stage}</Text></View>}
    {(job.tasks||[]).map(t=><TaskResult key={job.id+t.id} task={t} draftKey={job.id+t.id} openRoute={openRoute} disabled={busy} pick={p=>void send('Tiếp tục yêu cầu vừa rồi với '+p.name+' tại '+(p.address||'địa chỉ đã chọn')+'.',p)}/>)}
    {!job.tasks?.length&&!!job.answer&&<Notice>{plain(job.answer)}</Notice>}
    {job.pending_choices?.map(group=><View key={group.id} style={{gap:8}}>
      <Text style={{color:c.ink}}>Còn chờ bạn chọn · {group.target}</Text>
      {group.choices.map(p=><Button secondary key={p._id} disabled={busy}
        label={[p.name,p.address].filter(Boolean).join(' · ')}
        onPress={()=>void send('Chọn '+p.name+' cho '+group.target+'.',p)}/>)}
    </View>)}
    {!!job.error&&<Notice>{job.error}</Notice>}
    {!session.user&&!busy&&<Button label="Bắt đầu câu hỏi mới" secondary onPress={fresh}/>}
  </>}
  {waiting&&messageError}
 </ScrollView>
 <View style={{paddingHorizontal:18,paddingVertical:8,borderTopWidth:1,borderColor:c.line,backgroundColor:c.bg}}>
  <View style={{backgroundColor:c.paper,borderColor:c.line,borderWidth:1,borderRadius:16,padding:12,gap:8}}>
   <TextInput ref={input} multiline editable={!busy} maxLength={8000} accessibilityLabel="Câu hỏi về chuyến đi" placeholder={job?'Hỏi tiếp hoặc chỉnh yêu cầu…':'Nhập câu hỏi về chuyến đi…'} placeholderTextColor={c.muted} value={query} onChangeText={setQuery} style={{minHeight:48,maxHeight:112,textAlignVertical:'top',fontSize:16,color:c.ink,padding:4}}/>
   <View style={{flexDirection:'row',gap:8,justifyContent:'space-between',flexWrap:'wrap'}}>
    <Button secondary disabled={gpsBusy||busy} label={gpsBusy?'Đang lấy vị trí…':point?'Bỏ vị trí':'Gần tôi'} onPress={chat.toggleLocation}/>
    <Button disabled={busy||!query.trim()||gpsBusy} label="Gửi câu hỏi  ↗" onPress={()=>void send()}/>
   </View>
  </View>
 </View>
 {showHistory&&<ConversationHistory session={session} activeId={conversation?.id}
   switchWarning={switchWarning}
   onClose={()=>setShowHistory(false)} onOpen={openChat} onDelete={id=>{if(chat.onChatDeleted(id))scrollToStart();}}/>}
 </>
}
