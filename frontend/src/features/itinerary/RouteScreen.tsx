import React, { useRef, useState } from 'react';
import { ActivityIndicator, Alert, PanResponder, Pressable, ScrollView, StyleSheet, Text, useColorScheme, View } from 'react-native';
import type { Coordinate } from '../../shared/types/map';
import type { Day, OpenPlan, Plan, RouteEvent } from '../../shared/types/travel';
import { PlaceMap } from '../../shared/ui/PlaceMap';
import { clock, distance, eventLabel, evaluateOrder, money, orderForDay } from './compare';
import sample from './demo.json';
import ReplacementModal from './ReplacementModal';
import { useRouteMap, type RouteMode } from './useRouteMap';

const weekdays: Record<string, string> = {monday:'Thứ Hai',tuesday:'Thứ Ba',wednesday:'Thứ Tư',thursday:'Thứ Năm',friday:'Thứ Sáu',saturday:'Thứ Bảy',sunday:'Chủ nhật'};
const light = {bg:'#f8f7f1', ink:'#103d36', muted:'#48605a', accent:'#006b57', surface:'#ffffff', soft:'#e4eee7', line:'#cad8ce', warn:'#873713'};
const dark = {bg:'#13251f', ink:'#ecf3e9', muted:'#bdcec0', accent:'#8de2ba', surface:'#20362d', soft:'#2b483a', line:'#456554', warn:'#ffb195'};
type Palette = typeof light;
type Props = {
  plan?: OpenPlan; title?: string; apiBase:string;
  onSave?: (plan:Plan, title:string) => void | Promise<void>; onBack?:()=>void;
  onReplace:(plan:Plan)=>Promise<void>; saved:boolean; checkingSaved?:boolean;
  onDelete?:()=>void; deleting?:boolean;
};

function Button({label, action, c, primary, disabled, hint, danger}: {
  label:string; action:()=>void; c:Palette; primary?:boolean; disabled?:boolean; hint?:string; danger?:boolean;
}) {
  return <Pressable accessibilityRole="button" accessibilityLabel={hint ?? label} accessibilityState={{disabled:!!disabled}}
    disabled={disabled} onPress={action} style={({pressed})=>[s.button,{backgroundColor:primary?c.ink:c.soft,opacity:disabled?0.4:pressed?0.72:1}]}>
    <Text style={{fontWeight:'700',color:danger?c.warn:primary?c.bg:c.ink,textAlign:'center'}}>{label}</Text></Pressable>;
}

function DragHandle({name, color, finish, active, disabled}: {
  name:string; color:string; finish:(dy:number)=>void; active:(value:boolean)=>void; disabled:boolean;
}) {
  const callbacks = useRef({finish, active, disabled});
  callbacks.current = {finish, active, disabled};
  const [offset,setOffset] = useState(0);
  const pan = useRef(PanResponder.create({
    onStartShouldSetPanResponder:()=>!callbacks.current.disabled,
    onPanResponderGrant:()=>callbacks.current.active(true),
    onPanResponderMove:(_,g)=>setOffset(Math.max(-24,Math.min(24,g.dy))),
    onPanResponderRelease:(_,g)=>{setOffset(0);callbacks.current.active(false);callbacks.current.finish(g.dy);},
    onPanResponderTerminate:()=>{setOffset(0);callbacks.current.active(false);},
    onPanResponderTerminationRequest:()=>false,
  })).current;
  return <View {...pan.panHandlers} style={[s.handle,{transform:[{translateY:offset}]}]} accessible={false}>
    <Text accessible={false} accessibilityLabel={'Kéo '+name} style={{color,fontSize:23}}>≡</Text>
  </View>;
}

function DayRoute({day,depot,order,changeOrder,mode,setMode,api,c,isDemo,onDrag,onReplace,baseline,editingBlocked,routeActions,routeNotice}: {
  day:Day; depot?:string; order:number[]; changeOrder:(order:number[])=>void; mode:RouteMode;
  setMode:(mode:RouteMode)=>void; api:string; c:Palette; isDemo:boolean; onDrag:(value:boolean)=>void;
  onReplace:(stop:RouteEvent)=>void; baseline:string; editingBlocked:boolean;
  routeActions:React.ReactNode; routeNotice:React.ReactNode;
}) {
  const {context, loadState, retryContext, street, roadState, loadRoads, plannerPath, manualPath} =
    useRouteMap(api, day, depot, order, mode, isDemo);
  const [selected,select]=useState('');
  const [showPlanner,togglePlanner]=useState(true);
  const [showManual,toggleManual]=useState(true);
  const rowCenters=useRef<Record<number,number>>({});
  const original=orderForDay(day,undefined);
  const manualVisible = mode === 'manual' || mode === 'edit' || (mode === 'compare' && showManual);
  const plannerVisible = mode === 'plan' || (mode === 'compare' && showPlanner);
  const coordinates=(route:string[])=>route.flatMap(id=>{
    const p=context?.places.find(p=>p._id===id);
    return p ? [[p.longitude,p.latitude] as Coordinate] : [];
  });
  const restore=(from:number,to:number)=>{
    if(editingBlocked||to<0||to>=order.length||from===to)return;
    const next=[...order]; const [id]=next.splice(from,1); next.splice(to,0,id); changeOrder(next);
  };
  const planScore=context?evaluateOrder(day,original,depot,context,true):undefined;
  const same=order.every((v,i)=>v===i);
  const manualScore=context?evaluateOrder(day,order,depot,context,same):undefined;
  const displayed=mode==='plan'?original:order;
  const pinOrder=mode==='compare'&&!showManual&&showPlanner?original:displayed;
  const canReorder=mode==='edit'||mode==='compare';
  const chosen=context?.places.find(p=>p._id===selected);
  const togglePlace=(id:string)=>select(current=>current===id?'':id);
  const foot=(message:string,warning=false)=><Text style={[s.secondary,{color:warning?c.warn:c.muted}]}>{message}</Text>;
  if(!day.events.length)return <View style={[s.panel,{backgroundColor:c.surface}]}>{foot('Ngày này chưa có điểm ghé.')}</View>;
  return <View style={s.section}>
    {context && <PlaceMap
      places={context.places.map(p=>({...p,label:p._id===depot?'K':String(1+pinOrder.findIndex(i=>day.events[i]._id===p._id))}))}
      selectedId={selected} onSelect={togglePlace}
      plannerLine={plannerVisible?(street?.planned??coordinates(plannerPath)):undefined}
      manualLine={manualVisible?(street?.manual??coordinates(manualPath)):undefined}/>}
    {loadState==='loading'&&<ActivityIndicator color={c.accent} accessibilityLabel="Đang tải điểm trên bản đồ" />}
    {loadState==='error'&&<View style={s.row}>{foot('Chưa tải được dữ liệu để so sánh tuyến.',true)}
      <Button c={c} label="Thử lại" action={retryContext}/></View>}
    {chosen && <View style={[s.detail,{borderLeftColor:c.accent}]}>
      <View style={s.row}>
        <Text style={[s.stopName,{color:c.ink,flexShrink:1}]}>{chosen.name}</Text>
        <Button c={c} label="Thu gọn" hint="Thu gọn địa điểm" action={()=>select('')}/>
      </View>
      {foot(chosen.address??'Chưa có địa chỉ')}
    </View>}
    {context && <>
      <View style={s.row}>
        {mode==='compare'?<>
          <Button c={c} label={(showPlanner?'✓ ':'')+baseline+' · nét liền'} action={()=>togglePlanner(v=>!v)}/>
          <Button c={c} label={(showManual?'✓ ':'')+'Tự xếp · nét đứt'} action={()=>toggleManual(v=>!v)}/>
        </>:foot(mode==='plan'?baseline+' · Nét liền':'Tự xếp · Nét đứt')}
      </View>
      {mode==='compare'&&plannerVisible&&manualVisible&&foot('Số trên ghim theo thứ tự của bạn.')}
      <View style={s.row}>
        {foot(street?'Đường xe chạy theo OSRM':'Nét nối theo thứ tự ghé')}
        {!street && plannerPath.length>=2 && <Button c={c} label={roadState==='loading'?'Đang vẽ…':'Vẽ theo đường phố'} disabled={roadState==='loading'} action={loadRoads}/>}
      </View>
      {roadState==='error'&&foot('Dịch vụ đường phố chưa phản hồi. Các chỉ số vẫn lấy từ dữ liệu tuyến.',true)}
      {mode==='compare'&&planScore&&manualScore&&<View style={[s.panel,{backgroundColor:c.surface}]}>
        <Text style={[s.heading,{color:c.ink}]}>So sánh ngày {day.day}</Text>
        {[[baseline,planScore],['Tự xếp',manualScore]] .map(item=>{
          const label=item[0] as string, value=item[1] as typeof planScore;
          return <View key={label} style={[s.metricLine,{borderBottomColor:c.line}]}><Text style={{color:c.muted}}>{label}</Text>
            <Text style={[s.metric,{color:c.ink}]}>{value.minutes} phút  ·  {distance(value.km)}</Text></View>;
        })}
        <Text accessibilityLiveRegion="polite" style={[s.stopName,{color:c.accent}]}>
          {manualScore.minutes===planScore.minutes?'Hai tuyến bằng thời gian di chuyển':manualScore.minutes>planScore.minutes
            ?baseline+' tiết kiệm '+(manualScore.minutes-planScore.minutes)+' phút':'Tự xếp tiết kiệm '+(planScore.minutes-manualScore.minutes)+' phút'}
        </Text>
        {foot((context.estimated?'Có chặng ước tính từ tọa độ. ':'Ma trận di chuyển bằng ô tô. ')+(depot?'Đã tính chặng về khách sạn.':'Tính giữa các điểm ghé của ngày.'))}
        {[[baseline,planScore],['Tự xếp',manualScore]] .map(item=>{
          const label=item[0] as string, value=item[1] as typeof planScore;
          return <View key={label} style={{gap:4}}>
            <Text style={[s.strong,{color:c.ink}]}>{label} · {clock(value.returned)} kết thúc</Text>
            {foot(value.waiting+' phút chờ · '+value.warnings.length+' vi phạm thời gian'+(value.unknown.length?' · '+value.unknown.length+' điểm cần xác minh giờ':''))}
            {[...value.warnings,...value.unknown].map((msg,i)=><Text key={i} style={{color:c.warn}}>{msg}</Text>)}
          </View>;
        })}
        {foot('Kiểm tra giờ mở cửa, khung bữa ăn và giờ về khi có mốc. Các yêu cầu riêng của chuyến cần kiểm tra lại sau khi đổi thứ tự.')}
      </View>}
    </>}
    <View style={s.row}>
      <Text style={[s.heading,{color:c.ink}]}>{mode==='plan'?'Các điểm ghé':mode==='manual'?'Tuyến tự xếp':'Thứ tự của bạn'}</Text>
      {!canReorder&&<Button c={c} label="Tự xếp tuyến" disabled={day.events.length<2||editingBlocked} action={()=>setMode('edit')}/>}
      {mode==='plan'&&!same&&<Button c={c} label="Xem tuyến tự xếp" action={()=>setMode('manual')}/>}
      {mode!=='plan'&&<Button c={c} label={'Xem '+baseline} action={()=>setMode('plan')}/>}
    </View>
    {mode==='edit'&&foot('Kéo tay nắm hoặc dùng mũi tên để đổi vị trí.')}
    <View>
      {displayed.map((eventIdx,position)=>{
        const e=day.events[eventIdx];
        const visit=mode==='plan'?planScore?.visits[position]:manualScore?.visits[position];
        return <View key={e._id+'-'+eventIdx} onLayout={ev=>{const {y,height}=ev.nativeEvent.layout;rowCenters.current[eventIdx]=y+height/2;}}
          style={[s.stop,{borderBottomColor:c.line}]}>
          {canReorder&&<DragHandle name={e.name} color={c.muted} active={onDrag} disabled={editingBlocked} finish={dy=>{
            const target=(rowCenters.current[eventIdx]??0)+dy;
            const centers=displayed.map(j=>rowCenters.current[j]??0);
            const closest=centers.reduce((best,v,i)=>Math.abs(v-target)<Math.abs(centers[best]-target)?i:best,position);
            restore(position,closest);
          }}/>}
          <Pressable accessibilityRole="button" accessibilityLabel={'Điểm '+(position+1)+' '+e.name}
            accessibilityState={{expanded:e._id===selected}} onPress={()=>togglePlace(e._id)} style={s.stopBody}>
            <Text style={[s.kicker,{color:c.accent}]}>{position+1}  ·  {eventLabel[e.kind]??'Điểm ghé'}{visit?'  ·  '+clock(visit.start)+'–'+clock(visit.end):mode==='plan'?'  ·  '+clock(e.start)+'–'+clock(e.end):''}</Text>
            <Text style={[s.stopName,{color:c.ink}]}>{e.name}</Text>
            {mode==='compare'&&eventIdx!==position&&foot(baseline+' · Điểm '+(eventIdx+1))}
            {foot((visit?visit.minutes+' phút di chuyển · ':'')+(e.cost_vnd!=null?money(e.cost_vnd+(e.onsite_cost_vnd??0)):'Chưa có chi phí'))}
          </Pressable>
          {mode==='plan'&&<Button c={c} label="Đổi địa điểm" hint={'Đổi địa điểm '+e.name} disabled={editingBlocked} action={()=>onReplace(e)}/>}
          {canReorder&&<View><Button c={c} label="↑" hint={'Đưa '+e.name+' lên'} disabled={position===0||editingBlocked} action={()=>restore(position,position-1)}/>
            <Button c={c} label="↓" hint={'Đưa '+e.name+' xuống'} disabled={position===order.length-1||editingBlocked} action={()=>restore(position,position+1)}/></View>}
        </View>;
      })}
    </View>
    {mode!=='plan'&&<View style={s.actionRow}>
      {mode!=='compare'&&<Button c={c} label="So sánh" hint={'So sánh với '+baseline}
        disabled={!context||editingBlocked} action={()=>setMode('compare')}/>}
      {routeActions}
    </View>}
    {routeNotice}
  </View>;
}

export default function RouteScreen({plan:input,title,apiBase,onSave,onBack,onReplace,saved,checkingSaved,onDelete,deleting}:Props){
  const c=useColorScheme()==='dark'?dark:light;
  const plan=(input && 'plan' in input?{...input.plan,planning_status:input.planning_status??input.plan.planning_status}:input)??sample.plan as Plan;
  const [index,setIndex]=useState(0);
  const [mode,setMode]=useState<RouteMode|null>(null);
  const initialOrders=plan.manualOrders;
  const [draftOrders,setDraftOrders]=useState<Record<string,number[]>>({});
  const orders={...initialOrders,...draftOrders};
  const [dragging,setDragging]=useState(false);
  const [action,setAction]=useState<'save'|'remove'>();
  const [saveNotice,setSaveNotice]=useState('');
  const actionInProgress=useRef(false);
  const [replaceStop,setReplaceStop]=useState<RouteEvent|null>(null);
  const day=plan.days?.[index];
  const heading=title??(plan.source==='e2e_033'?'Hai ngày ở Sài Gòn':'Lịch trình của bạn');
  if(!day)return <View style={[s.root,s.section,{backgroundColor:c.bg}]}><Text style={{color:c.ink}}>Lịch trình chưa có ngày tham quan.</Text>
    {onBack&&<Button c={c} label="Quay lại" action={onBack}/>}</View>;
  const order=orderForDay(day,orders);
  const dayHasSavedOrder=orderForDay(day,initialOrders).some((position,i)=>position!==i);
  const dayHasCustomOrder=dayHasSavedOrder||order.some((position,i)=>position!==i);
  const activeMode=mode??(saved&&dayHasSavedOrder?'manual':'plan');
  const orderChanged=plan.days.some(d=>{
    const previous=orderForDay(d,initialOrders);
    return orderForDay(d,orders).some((position,i)=>position!==previous[i]);
  });
  const editingBlocked=!!action||!!deleting||!!checkingSaved;
  const canSave=!editingBlocked&&(!saved||orderChanged);
  const saveLabel=action==='save'?'Đang lưu…':checkingSaved?'Đang kiểm tra…':orderChanged?'Lưu tuyến tự xếp':'Lưu lịch';
  const needsAttention=['relaxed','asked_conflict','partial'].includes(plan.planning_status??'');
  const save=async()=>{
    if(!onSave||!canSave||actionInProgress.current)return;
    actionInProgress.current=true;
    setAction('save');
    setSaveNotice('');
    try{
      await onSave({...plan,manualOrders:orders},heading);
      setDraftOrders({});
      if(orderChanged)setSaveNotice('Đã lưu tuyến tự xếp.');
    }
    catch{Alert.alert('Chưa lưu được lịch','Vui lòng thử lại.');}
    finally{actionInProgress.current=false;setAction(undefined);}
  };
  const removeManualOrder=()=>{
    if(!dayHasCustomOrder||editingBlocked||actionInProgress.current)return;
    Alert.alert('Xóa tuyến tự xếp?',`Ngày ${day.day} sẽ trở về thứ tự của ${plan.edited?'lịch đã chỉnh':'Planning'}.`,[
      {text:'Giữ lại',style:'cancel'},
      {text:'Xóa tuyến',style:'destructive',onPress:async()=>{
        if(actionInProgress.current)return;
        actionInProgress.current=true;
        setAction('remove');
        setSaveNotice('');
        try{
          if(saved&&dayHasSavedOrder&&onSave){
            const remaining={...initialOrders};
            delete remaining[day.day];
            await onSave({...plan,manualOrders:remaining},heading);
          }
          setDraftOrders(current=>{
            const remaining={...current};
            delete remaining[day.day];
            if(!saved&&dayHasSavedOrder)remaining[day.day]=orderForDay(day,undefined);
            return remaining;
          });
          setMode('plan');
          setSaveNotice('Đã xóa tuyến tự xếp ngày '+day.day+'.');
        }catch{Alert.alert('Chưa xóa được tuyến tự xếp','Vui lòng thử lại.');}
        finally{actionInProgress.current=false;setAction(undefined);}
      }},
    ]);
  };
  const saveInList=activeMode!=='plan';
  const saveButton=onSave&&(!saved||orderChanged||action==='save')
    ?<Button c={c} primary={saveInList} label={saveInList&&orderChanged&&!action?'Lưu tuyến':saveLabel}
      hint={saveLabel} disabled={!canSave} action={save}/>:null;
  const removeButton=dayHasCustomOrder&&<Button c={c} danger label={action==='remove'?'Đang xóa…':'Xóa tuyến'}
    hint="Xóa tuyến tự xếp" disabled={editingBlocked} action={removeManualOrder}/>;
  const saveStatus=saveNotice?<Text accessibilityLiveRegion="polite" style={{color:c.accent}}>{saveNotice}</Text>:null;
  return <><ScrollView scrollEnabled={!dragging} style={[s.root,{backgroundColor:c.bg}]} contentContainerStyle={s.content}>
    <View style={s.top}>{onBack&&<Button c={c} label="‹ Quay lại" disabled={!!action||!!deleting} action={onBack}/>}
      {!saveInList&&saveButton}
      {onDelete&&<Pressable accessibilityRole="button" accessibilityState={{disabled:editingBlocked}}
        disabled={editingBlocked} onPress={onDelete} style={s.button}>
        <Text style={{color:c.warn,fontWeight:'700'}}>{deleting?'Đang xóa…':'Xóa lịch'}</Text>
      </Pressable>}
    </View>
    <Text style={[s.kicker,{color:c.accent}]}>{plan.source==='e2e_033'?'Lịch mẫu · TP.HCM':'Lịch trình · TP.HCM'}</Text>
    <Text style={[s.title,{color:c.ink}]}>{heading}</Text>
    <Text style={{color:c.muted}}>{plan.days.length} ngày{typeof plan.costs?.total==='number'?'  ·  Ước tính '+money(plan.costs.total):''}</Text>
    {plan.status==='OPTIMAL'&&<Text style={{color:c.muted}}>CP-SAT xác nhận tối ưu theo mô hình.</Text>}
    {plan.status==='FEASIBLE'&&<Text style={{color:c.muted}}>CP-SAT tìm thấy nghiệm khả thi theo mô hình.</Text>}
    {needsAttention&&<View style={[s.panel,{backgroundColor:c.surface}]}><Text style={[s.heading,{color:c.warn}]}>Cần xác nhận</Text>
      <Text style={{color:c.ink}}>Một số thông tin của lịch cần điều chỉnh hoặc xác minh.</Text>
      {plan.check?.requirements?.filter(r=>r.status!=='pass').map((r,i)=><Text key={i} style={{color:c.warn}}>{r.source_text} {r.evidence}</Text>)}
      {plan.check?.environment_errors?.map((msg,i)=><Text key={i} style={{color:c.warn}}>{msg}</Text>)}
    </View>}
    <View style={s.row}>{plan.days.map((d,i)=><Button key={d.day} c={c} primary={i===index}
      label={'Ngày '+d.day+' · '+(weekdays[d.weekday]??d.weekday)} disabled={!!action} action={()=>{setIndex(i);setMode(null);setDragging(false);setSaveNotice('');}}/>)}</View>
    <DayRoute key={day.day+':'+day.events.map(e=>e._id).join(',')} api={apiBase} day={day} depot={plan.hotel?._id} c={c} mode={activeMode} setMode={setMode}
      order={order} isDemo={plan.source==='e2e_033'} onDrag={setDragging}
      onReplace={setReplaceStop} baseline={plan.edited?'Lịch đã chỉnh':'Planning'} editingBlocked={editingBlocked}
      routeActions={<>{saveButton}{removeButton}</>} routeNotice={saveStatus}
      changeOrder={next=>{setSaveNotice('');setDraftOrders(values=>({...values,[day.day]:next}));}}/>
  </ScrollView>
  {replaceStop&&<ReplacementModal apiBase={apiBase} plan={plan} day={day} stop={replaceStop}
    onClose={()=>setReplaceStop(null)} onApply={async next=>{
      await onReplace({...next,manualOrders:initialOrders});
      setSaveNotice('');
    }}/>}
  </>;
}

const s=StyleSheet.create({
  root:{flex:1},content:{paddingHorizontal:20,paddingTop:12,paddingBottom:36,gap:12},
  section:{gap:14},top:{flexDirection:'row',justifyContent:'space-between',gap:8,flexWrap:'wrap'},
  row:{flexDirection:'row',alignItems:'center',gap:8,flexWrap:'wrap'},panel:{padding:16,gap:10,borderRadius:16},
  actionRow:{flexDirection:'row',alignItems:'stretch',gap:8,flexWrap:'wrap'},
  title:{fontWeight:'700',fontSize:29,lineHeight:35},heading:{fontSize:20,fontWeight:'700'},
  strong:{fontWeight:'700'},kicker:{fontSize:13,fontWeight:'700'},stopName:{fontSize:16,fontWeight:'600'},
  secondary:{fontSize:14,lineHeight:20},button:{minHeight:48,minWidth:48,borderRadius:12,paddingHorizontal:12,paddingVertical:9,justifyContent:'center',alignItems:'center'},
  detail:{borderLeftWidth:3,paddingLeft:12,gap:4},metricLine:{flexDirection:'row',gap:12,flexWrap:'wrap',justifyContent:'space-between',paddingVertical:6,borderBottomWidth:1},
  metric:{fontSize:18,fontWeight:'700',fontVariant:['tabular-nums']},stop:{borderBottomWidth:1,paddingVertical:8,flexDirection:'row',alignItems:'center',gap:8},
  stopBody:{minHeight:54,flex:1,justifyContent:'center',gap:4},handle:{width:48,minHeight:70,alignItems:'center',justifyContent:'center'},
});
