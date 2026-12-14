import React from 'react';
import { Pressable, Text, TextInput, TextInputProps, useColorScheme, View } from 'react-native';
const light = {bg:'#F6F5EE',paper:'#FFFFFF',ink:'#132F2B',muted:'#4D625B',line:'#C9D3C9',accent:'#006450',hero:'#123E36',soft:'#DEEBE1',danger:'#983823'};
const dark = {bg:'#11221F',paper:'#1C302B',ink:'#EDF5ED',muted:'#B6C9BD',line:'#53675F',accent:'#91DDC6',hero:'#153F36',soft:'#29473C',danger:'#FFB4A2'};
export const usePalette = () => useColorScheme()==='dark'?dark:light;
export function Button({label,onPress,secondary=false,disabled=false}:{label:string;onPress:()=>void;secondary?:boolean;disabled?:boolean}){
 const c=usePalette();
 return <Pressable accessibilityRole="button" accessibilityState={{disabled}} disabled={disabled} onPress={onPress} style={({pressed})=>({minHeight:48,justifyContent:'center',alignItems:'center',borderRadius:12,paddingHorizontal:16,paddingVertical:10,backgroundColor:secondary?c.soft:c.accent,opacity:disabled?.5:pressed?.8:1})}>
   <Text style={{fontWeight:'700',textAlign:'center',color:secondary?c.ink:c.bg}}>{label}</Text>
 </Pressable>
}
export function Heading({children}:{children:React.ReactNode}){const c=usePalette();return <Text accessibilityRole="header" style={{fontSize:27,fontWeight:'700',color:c.ink,letterSpacing:-.6}}>{children}</Text>}
export function Notice({children}:{children:React.ReactNode}){const c=usePalette();return <Text accessibilityLiveRegion="polite" style={{color:c.ink,backgroundColor:c.soft,padding:12,borderRadius:10,fontSize:15}}>{children}</Text>}
export function Field({label,...props}:TextInputProps & {label:string;ref?:React.Ref<TextInput>}){const c=usePalette();return <View style={{gap:6}}>
 <Text style={{fontWeight:'600',color:c.ink}}>{label}</Text>
 <TextInput accessibilityLabel={label} placeholderTextColor={c.muted} {...props} style={[{borderWidth:1,borderColor:c.line,borderRadius:12,minHeight:48,padding:12,color:c.ink,backgroundColor:c.paper},props.style]}/>
 </View>}
