import { request } from '../../shared/api/client';
import type { ApiSession, User } from '../../shared/types/session';

export function authenticate(session: ApiSession, mode: 'login' | 'register', email: string, password: string) {
  return request<{ token: string; user: User }>('/auth/' + mode, session, 'POST', { email, password });
}

export function requestPasswordReset(session: ApiSession, email: string) {
  return request<{ message: string }>('/auth/forgot', session, 'POST', { email });
}

export function resetPassword(session: ApiSession, token: string, password: string) {
  return request<{ message: string }>('/auth/reset', session, 'POST', { token, password });
}

export async function getAccount(session: ApiSession) {
  return (await request<{ user: User }>('/me', session)).user;
}

export function signOut(session: ApiSession) {
  return request('/auth/logout', session, 'POST');
}
