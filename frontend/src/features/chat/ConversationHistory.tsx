import React, {useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Alert, Modal, Pressable, ScrollView, StyleSheet, Text, View} from 'react-native';
import {SafeAreaView} from 'react-native-safe-area-context';
import type {Session} from '../../shared/types/session';
import {deleteConversation, getConversation, listConversations, type Conversation, type ConversationSummary} from './chat-api';
import {Button, Heading, Notice, usePalette} from '../../shared/ui/ui';

type History = Awaited<ReturnType<typeof listConversations>>;
type Props = {
  session:Session; activeId?:string; switchWarning?:string;
  onClose:()=>void; onOpen:(conversation:Conversation)=>void; onDelete:(id:string)=>void;
};

export default function ConversationHistory({session,activeId,switchWarning,onClose,onOpen,onDelete}:Props){
  const c=usePalette();
  const [history,setHistory]=useState<History>();
  const [retry,setRetry]=useState(0);
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState('');
  const [working,setWorking]=useState('');
  const lock=useRef(false);
  const {token,guest}=session;

  useEffect(()=>{
    let current=true;
    setLoading(true);
    setError('');
    listConversations({token,guest})
      .then(value=>{if(current)setHistory(value);})
      .catch(cause=>{if(current)setError((cause as Error).message);})
      .finally(()=>{if(current)setLoading(false);});
    return ()=>{current=false;};
  },[token,guest,retry]);

  async function run<T>(id:string, action:()=>Promise<T>){
    if(lock.current)return;
    lock.current=true;
    setWorking(id);
    setError('');
    try{return await action();}
    catch(cause){setError((cause as Error).message);}
    finally{lock.current=false;setWorking('');}
  }

  function open(row:ConversationSummary){
    const apply=async()=>{
      const result=await run(row.id,()=>getConversation(session,row.id));
      if(result)onOpen(result);
    };
    if(switchWarning&&row.id!==activeId){
      Alert.alert('Mở cuộc chat khác?',switchWarning,[
        {text:'Ở lại',style:'cancel'},{text:'Mở cuộc chat',onPress:apply},
      ]);
    }else apply();
  }

  function remove(row:ConversationSummary){
    Alert.alert('Xóa cuộc chat?',row.title,[
      {text:'Giữ lại',style:'cancel'},
      {text:'Xóa cuộc chat',style:'destructive',onPress:()=>void run(row.id,async()=>{
        await deleteConversation(session,row.id);
        setHistory(current=>current&&({...current,conversations:current.conversations.filter(item=>item.id!==row.id)}));
        onDelete(row.id);
      })},
    ]);
  }

  const close=()=>{if(!lock.current)onClose();};
  return <Modal animationType="none" onRequestClose={close}>
    <SafeAreaView style={[s.screen,{backgroundColor:c.bg}]}>
      <View style={[s.header,{borderBottomColor:c.line}]}>
        <Heading>Lịch sử chat</Heading>
        <Button secondary label="Đóng" disabled={!!working} onPress={close}/>
      </View>
      <ScrollView contentContainerStyle={s.content}>
        {!!error&&<><Notice>{error}</Notice><Button secondary label="Tải lại lịch sử" onPress={()=>setRetry(x=>x+1)}/></>}
        {loading?<ActivityIndicator color={c.accent} accessibilityLabel="Đang tải lịch sử chat"/>:history&&<>
          <Text style={{color:c.muted}}>{history.conversations.length}/{history.limit} cuộc chat đã lưu</Text>
          {!history.conversations.length&&<Notice>Khi có câu trả lời, bấm Lưu cuộc chat để xem lại và hỏi tiếp ở đây.</Notice>}
          {history.conversations.map(row=><View key={row.id} style={[s.row,{borderColor:c.line}]}>
            <Pressable accessibilityRole="button" accessibilityLabel={'Mở cuộc chat '+row.title}
              accessibilityState={{disabled:!!working,selected:activeId===row.id}} disabled={!!working}
              onPress={()=>open(row)} style={s.titleBlock}>
              <Text numberOfLines={2} style={[s.title,{color:c.ink}]}>{row.title}</Text>
              <Text style={{color:c.muted}}>{new Date(row.updated_at).toLocaleString('vi-VN',{dateStyle:'short',timeStyle:'short'})}
                {activeId===row.id?' · Đang mở':''}</Text>
            </Pressable>
            {working===row.id?<ActivityIndicator color={c.accent} accessibilityLabel="Đang xử lý cuộc chat"/>:
              <Pressable accessibilityRole="button" accessibilityLabel={'Xóa cuộc chat '+row.title}
                accessibilityState={{disabled:!!working}} disabled={!!working} onPress={()=>remove(row)} style={s.remove}>
                <Text style={{color:c.danger,fontWeight:'600'}}>Xóa</Text>
              </Pressable>}
          </View>)}
        </>}
      </ScrollView>
    </SafeAreaView>
  </Modal>;
}

const s=StyleSheet.create({
  screen:{flex:1},
  header:{paddingHorizontal:18,paddingVertical:10,flexDirection:'row',alignItems:'center',justifyContent:'space-between',gap:8,flexWrap:'wrap',borderBottomWidth:1},
  content:{padding:18,gap:14},
  row:{flexDirection:'row',alignItems:'center',borderBottomWidth:1,gap:8},
  titleBlock:{flex:1,minHeight:64,justifyContent:'center',paddingVertical:8,gap:6},
  title:{fontSize:16,fontWeight:'700'},
  remove:{minWidth:48,minHeight:48,justifyContent:'center',alignItems:'center',paddingHorizontal:8},
});
