import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, Alert, KeyboardAvoidingView, Platform, Pressable, ScrollView,
  StyleSheet, Text, View,
} from 'react-native';
import { ApiError } from '../../shared/api/client';
import type { Session } from '../../shared/types/session';
import { Button, Field, Heading, Notice, usePalette } from '../../shared/ui/ui';
import { authenticate, getAccount, requestPasswordReset, resetPassword, signOut } from './account-api';
import { clearAccount, persistAccount } from './session-storage';

type Props = { session: Session; onSession: (session: Session) => void; onBack: () => void };
type FormMode = 'login' | 'register' | 'forgot' | 'reset';

const authLabels: Record<FormMode, string> = {
  login: 'Đăng nhập',
  register: 'Tạo tài khoản',
  forgot: 'Gửi mã đặt lại',
  reset: 'Đổi mật khẩu',
};

function messageFor(error: unknown) {
  return error instanceof Error ? error.message : 'Chưa hoàn thành thao tác. Vui lòng thử lại.';
}

function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const locked = useRef(false);
  async function run(action: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (cause) {
      setError(messageFor(cause));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return { busy, error, setError, run };
}

function ActionLink({ label, onPress, disabled = false }: {
  label: string; onPress: () => void; disabled?: boolean;
}) {
  const palette = usePalette();
  return (
    <Pressable accessibilityRole="button" accessibilityState={{ disabled }}
      onPress={onPress} disabled={disabled}
      style={({ pressed }) => [styles.link, { opacity: pressed || disabled ? 0.55 : 1 }]}>
      <Text style={[styles.linkText, { color: palette.accent }]}>{label}</Text>
    </Pressable>
  );
}

function ErrorText({ children }: { children: string }) {
  const palette = usePalette();
  if (!children) return null;
  return <Text accessibilityRole="alert" accessibilityLiveRegion="assertive"
    style={[styles.body, { color: palette.danger }]}>{children}</Text>;
}

function AuthForm({ session, onSession }: Omit<Props, 'onBack'>) {
  const palette = usePalette();
  const [mode, setMode] = useState<FormMode>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [token, setToken] = useState('');
  const [visible, setVisible] = useState(false);
  const [notice, setNotice] = useState('');
  const { busy, error, setError, run } = useAction();

  function changeMode(next: FormMode) {
    setMode(next);
    setError('');
    setNotice('');
    setPassword('');
    setToken('');
    setVisible(false);
  }

  async function submit() {
    await run(async () => {
      const address = email.trim();
      if (mode !== 'reset' && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(address)) {
        throw new Error('Vui lòng nhập địa chỉ email hợp lệ.');
      }
      if (mode === 'forgot') {
        const response = await requestPasswordReset(session, address);
        changeMode('reset');
        setNotice(response.message);
        return;
      }
      if ((mode === 'reset' || mode === 'register') && password.length < 8) {
        throw new Error('Mật khẩu cần ít nhất 8 ký tự.');
      }
      if (mode === 'reset') {
        if (!token.trim()) throw new Error('Vui lòng dán mã đặt lại trong email.');
        const response = await resetPassword(session, token.trim(), password);
        changeMode('login');
        setNotice(response.message);
        return;
      }
      if (!password) throw new Error('Vui lòng nhập mật khẩu.');
      const auth = await authenticate(session, mode, address, password);
      await persistAccount(auth.token, auth.user);
      setPassword('');
      onSession({ guest: session.guest, ...auth });
    });
  }

  return (
    <View style={styles.section}>
      <Heading>{mode === 'forgot' ? 'Khôi phục mật khẩu' : authLabels[mode]}</Heading>
      {mode === 'login' && <Text style={[styles.body, { color: palette.muted }]}>Đăng nhập để lưu lịch trình và cuộc chat vào tài khoản.</Text>}
      {notice ? <Notice>{notice}</Notice> : null}
      {mode !== 'reset' && <Field label="Email" value={email} onChangeText={setEmail}
        keyboardType="email-address" autoComplete="email" autoCapitalize="none"
        autoCorrect={false} editable={!busy} maxLength={254} />}
      {mode === 'reset' && <Field label="Mã đặt lại trong email" value={token} onChangeText={setToken}
        autoCapitalize="none" autoCorrect={false} autoComplete="one-time-code" editable={!busy} maxLength={256} />}
      {mode !== 'forgot' && (
        <View>
          <Field label={mode === 'reset' ? 'Mật khẩu mới (ít nhất 8 ký tự)' :
            mode === 'register' ? 'Mật khẩu (ít nhất 8 ký tự)' : 'Mật khẩu'}
            value={password} onChangeText={setPassword} secureTextEntry={!visible}
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            autoCapitalize="none" autoCorrect={false} editable={!busy}
            maxLength={256} returnKeyType="go" onSubmitEditing={submit} />
          <ActionLink disabled={busy} label={visible ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'} onPress={() => setVisible(!visible)} />
        </View>
      )}
      <ErrorText>{error}</ErrorText>
      <Button disabled={busy} label={busy ? 'Đang xử lý…' : authLabels[mode]} onPress={submit} />
      {mode === 'login' ? (
        <View style={styles.actions}>
          <ActionLink disabled={busy} label="Tạo tài khoản" onPress={() => changeMode('register')} />
          <ActionLink disabled={busy} label="Quên mật khẩu?" onPress={() => changeMode('forgot')} />
        </View>
      ) : (
        <View style={styles.actions}>
          <ActionLink disabled={busy} label="Về đăng nhập" onPress={() => changeMode('login')} />
          {mode === 'forgot' && <ActionLink disabled={busy} label="Đã có mã" onPress={() => changeMode('reset')} />}
          {mode === 'reset' && <ActionLink disabled={busy} label="Yêu cầu mã mới" onPress={() => changeMode('forgot')} />}
        </View>
      )}
    </View>
  );
}

function Profile({ session, onSession }: Omit<Props, 'onBack'>) {
  const palette = usePalette();
  const [email, setEmail] = useState(session.user?.email);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const { busy, error, run } = useAction();
  const { token, guest } = session;

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError('');
    getAccount({ guest, token })
      .then(user => { if (active) setEmail(user.email); })
      .catch(cause => { if (active) setLoadError(messageFor(cause)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [guest, token, refresh]);

  const logout = () => run(async () => {
    let offline = false;
    try {
      await signOut(session);
    } catch (cause) {
      offline = !(cause instanceof ApiError && cause.status === 401);
    }
    await clearAccount();
    onSession({ token: null, user: null, guest });
    if (offline) Alert.alert('Đã đăng xuất trên thiết bị', 'Chưa thể xác nhận đóng phiên trên máy chủ.');
  });

  return (
    <View style={styles.section}>
      <Heading>Hồ sơ cá nhân</Heading>
      <Text selectable style={[styles.email, { color: palette.ink }]}>{email}</Text>
      {loading && <ActivityIndicator accessibilityLabel="Đang tải hồ sơ" color={palette.accent} />}
      {!!loadError && <View style={styles.section}>
        <ErrorText>{loadError}</ErrorText>
        <Button secondary label="Tải lại hồ sơ" onPress={() => setRefresh(value => value + 1)} />
      </View>}
      <ErrorText>{error}</ErrorText>
      <Button secondary label="Đăng xuất" onPress={logout} disabled={busy} />
    </View>
  );
}

export default function AccountScreen({ session, onSession, onBack }: Props) {
  const palette = usePalette();
  const back = useCallback(() => onBack(), [onBack]);
  return (
    <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      style={[styles.page, { backgroundColor: palette.bg }]}>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={styles.content}>
        <ActionLink label="‹  Quay lại" onPress={back} />
        {session.token && session.user
          ? <Profile key={session.token} session={session} onSession={onSession} />
          : <AuthForm session={session} onSession={onSession} />}
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1 },
  content: { paddingHorizontal: 20, paddingTop: 4, paddingBottom: 48, gap: 12,
    width: '100%', maxWidth: 600, alignSelf: 'center' },
  section: { gap: 14 },
  body: { fontSize: 16 },
  email: { fontSize: 18, fontWeight: '500' },
  link: { alignSelf: 'flex-start', minHeight: 48, minWidth: 48,
    justifyContent: 'center', paddingHorizontal: 10, borderRadius: 12 },
  linkText: { fontWeight: '600', fontSize: 15 },
  actions: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8 },
});
