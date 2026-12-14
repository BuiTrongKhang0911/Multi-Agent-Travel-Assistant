import { Platform } from 'react-native';
import type { ApiSession } from '../types/session';

export const API = (process.env.EXPO_PUBLIC_API_URL || (__DEV__ && Platform.OS === 'android' ? 'http://10.0.2.2:8765' : '')).replace(/\/$/, '');

export class ApiError extends Error { constructor(public status:number, message:string){super(message)} }

export async function request<T>(path:string, session:ApiSession, method='GET', body?:object):Promise<T>{
  if (!API) throw new Error('Chưa cấu hình địa chỉ máy chủ.');
  if (!__DEV__ && !API.startsWith('https://')) throw new Error('Kết nối tài khoản cần HTTPS.');
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(),20000);
  try {
    const response = await fetch(API+path,{method,signal:controller.signal,headers:{
      'Content-Type':'application/json', ...(session.token ? { Authorization:'Bearer '+session.token } : {'X-Guest-Token':session.guest}),
    },body:body ? JSON.stringify(body) : undefined});
    const data = await response.json().catch(()=>({}));
    if (!response.ok) throw new ApiError(response.status, typeof data.detail === 'string' ? data.detail : 'Máy chủ chưa xử lý được yêu cầu.');
    return data as T;
  }catch(error){
    if(error instanceof ApiError) throw error;
    throw new Error('Chưa kết nối được máy chủ. Kiểm tra mạng rồi thử lại.');
  }finally{ clearTimeout(timeout); }
}
