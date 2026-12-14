import { useEffect, useRef, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import * as Location from 'expo-location';
import { ApiError } from '../../shared/api/client';
import type { Session } from '../../shared/types/session';
import {
  finished, getConversation, getJob, saveConversation, submitJob,
  type Conversation, type ConversationSummary, type Job, type Place, type Position,
} from './chat-api';

export function useChat(session: Session) {
  const [query, setQuery] = useState('');
  const [job, setJob] = useState<Job | null>(null);
  const [history, setHistory] = useState<Job[]>([]);
  const [conversation, setConversation] = useState<ConversationSummary>();
  const [resume, setResume] = useState('');
  const [retry, setRetry] = useState(0);
  const [ready, setReady] = useState(false);
  const [sending, setSending] = useState(false);
  const [savingChat, setSavingChat] = useState(false);
  const [error, setError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [point, setPoint] = useState<Position | null>(null);
  const [gpsBusy, setGpsBusy] = useState(false);
  const sendingLock = useRef(false);
  const saveLock = useRef(false);
  const lastKey = 'saigon.job.' + (session.user?.id || 'guest');
  const { token, guest } = session;

  function showConversation(saved: Conversation) {
    const { turns, ...header } = saved;
    const latest = turns.at(-1) ?? null;
    setConversation(header);
    setHistory(turns.slice(0, -1));
    setJob(latest);
    setResume(latest && !finished(latest.status) ? latest.id : '');
    setError('');
    setSaveError('');
  }

  useEffect(() => {
    let alive = true;
    async function restore() {
      try {
        const stored = await AsyncStorage.getItem(lastKey);
        if (!alive || !stored) return;
        if (token && stored.startsWith('{')) {
          const { conversationId } = JSON.parse(stored);
          if (!conversationId) return;
          const saved = await getConversation({ token, guest }, conversationId);
          if (alive) showConversation(saved);
        } else {
          setResume(stored);
        }
      } catch (cause) {
        if (!alive) return;
        if (cause instanceof ApiError && cause.status === 404) {
          void AsyncStorage.removeItem(lastKey).catch(() => {});
        } else {
          setError((cause as Error).message);
        }
      } finally {
        if (alive) setReady(true);
      }
    }
    void restore();
    return () => { alive = false; };
  }, [lastKey, token, guest]);

  useEffect(() => {
    if (!resume) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const fresh = await getJob({ token, guest }, resume);
        if (!alive) return;
        setJob(fresh);
        setError('');
        if (finished(fresh.status)) setResume('');
        else timer = setTimeout(poll, 2000);
      } catch (cause) {
        if (!alive) return;
        setError((cause as Error).message);
        if (cause instanceof ApiError && cause.status === 404) {
          setResume('');
          setJob(null);
          setHistory([]);
          setConversation(undefined);
          void AsyncStorage.removeItem(lastKey).catch(() => {});
        }
      }
    }
    void poll();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [resume, retry, token, guest, lastKey]);

  const waiting = sending || !!resume || (!!job && !finished(job.status));
  const busy = !ready || waiting || savingChat;
  function canSwitch() {
    return !busy && !saveLock.current && !sendingLock.current;
  }

  async function send(text: string, selectedPlace?: Place) {
    const request = text.trim();
    if (!canSwitch() || !request) return false;
    sendingLock.current = true;
    setSending(true);
    setError('');
    try {
      const next = await submitJob(session, {
        query: request,
        parent_id: job?.id,
        conversation_id: conversation?.id,
        selected_place_id: selectedPlace?._id,
        clarification_id: selectedPlace?.clarification_id,
        location: point,
      });
      if (job) setHistory(items => [...items, job]);
      setJob(next);
      setQuery('');
      setResume(next.id);
      if (!conversation) void AsyncStorage.setItem(lastKey, next.id).catch(() => {});
      return true;
    } catch (cause) {
      setError((cause as Error).message);
      return false;
    } finally {
      sendingLock.current = false;
      setSending(false);
    }
  }

  async function toggleLocation() {
    if (point) {
      setPoint(null);
      return;
    }
    setGpsBusy(true);
    setError('');
    try {
      const permission = await Location.requestForegroundPermissionsAsync();
      if (permission.status !== 'granted') {
        throw new Error('Bạn có thể nhập tên đường hoặc khu vực vào câu hỏi.');
      }
      const { coords } = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
      setPoint({ latitude: coords.latitude, longitude: coords.longitude });
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setGpsBusy(false);
    }
  }

  function rememberConversation(saved: Conversation) {
    showConversation(saved);
    void AsyncStorage.setItem(lastKey, JSON.stringify({ conversationId: saved.id })).catch(() => {});
  }

  async function saveChat() {
    if (!job || !session.user || conversation || !canSwitch()) return;
    saveLock.current = true;
    setSavingChat(true);
    setSaveError('');
    try {
      rememberConversation(await saveConversation(session, job.id));
    } catch (cause) {
      setSaveError((cause as Error).message);
    } finally {
      saveLock.current = false;
      setSavingChat(false);
    }
  }

  function openChat(saved: Conversation) {
    if (saved.id !== conversation?.id) setQuery('');
    rememberConversation(saved);
  }

  function startNewChat() {
    setHistory([]);
    setJob(null);
    setResume('');
    setError('');
    setQuery('');
    setConversation(undefined);
    setSaveError('');
    void AsyncStorage.removeItem(lastKey).catch(() => {});
  }

  function onChatDeleted(id: string) {
    setSaveError('');
    if (id !== conversation?.id) return false;
    startNewChat();
    return true;
  }

  return {
    query, setQuery, job, history, conversation, resume, waiting, busy, savingChat, error, saveError,
    point, gpsBusy, canSwitch, send, toggleLocation, saveChat, openChat, startNewChat, onChatDeleted,
    reconnect: () => setRetry(n => n + 1),
  };
}
