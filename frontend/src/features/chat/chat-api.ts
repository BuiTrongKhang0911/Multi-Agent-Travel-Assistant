import { request } from '../../shared/api/client';
import type { ApiSession } from '../../shared/types/session';
import type { Plan } from '../../shared/types/travel';

export type Place = {
  _id: string;
  clarification_id?: string;
  name: string;
  address?: string;
  latitude?: number;
  longitude?: number;
  description?: string;
  narration?: string;
};

export type Task = {
  id: string;
  agent: string;
  status: string;
  answer?: string;
  places?: Place[];
  choices?: Place[];
  plan?: Plan;
  planning_status?: string;
  checks?: unknown;
};

export type Job = {
  id: string;
  query: string;
  stage: string;
  status: string;
  answer?: string;
  error?: string;
  tasks: Task[];
  pending_choices?: {id:string; target:string; choices:Place[]}[];
  conversation_id?: string;
};

export type ConversationSummary = { id: string; title: string; created_at: string; updated_at: string };
export type Conversation = ConversationSummary & { turns: Job[] };
type History = { conversations: ConversationSummary[]; limit: number };
export type Position = { latitude: number; longitude: number };
type NewJob = {
  query: string;
  parent_id?: string;
  conversation_id?: string;
  selected_place_id?: string;
  clarification_id?: string;
  location: Position | null;
};

export function submitJob(session: ApiSession, job: NewJob) {
  return request<Job>('/jobs', session, 'POST', job);
}

export function getJob(session: ApiSession, id: string) {
  return request<Job>('/jobs/' + id, session);
}

export function listConversations(session: ApiSession) {
  return request<History>('/conversations', session);
}

export async function getConversation(session: ApiSession, id: string) {
  return (await request<{ conversation: Conversation }>('/conversations/' + id, session)).conversation;
}

export async function saveConversation(session: ApiSession, jobId: string) {
  return (await request<{ conversation: Conversation }>('/conversations', session, 'POST', { job_id: jobId })).conversation;
}

export function deleteConversation(session: ApiSession, id: string) {
  return request('/conversations/' + id, session, 'DELETE');
}

export function finished(status: string) {
  return ['completed', 'partial', 'failed'].includes(status);
}
