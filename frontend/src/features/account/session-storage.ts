import * as Crypto from 'expo-crypto';
import * as SecureStore from 'expo-secure-store';
import type { Session, User } from '../../shared/types/session';

const guestKey = 'travel.guest';
const accountKey = 'travel.account';

export async function loadSession(): Promise<Session> {
  let guest = await SecureStore.getItemAsync(guestKey);
  if (!guest) {
    guest = Crypto.randomUUID() + Crypto.randomUUID();
    await SecureStore.setItemAsync(guestKey, guest);
  }
  const cached = await SecureStore.getItemAsync(accountKey);
  if (cached) {
    const { token, user } = JSON.parse(cached);
    return { guest, token, user };
  }
  return { guest, token: null, user: null };
}

export async function persistAccount(token: string, user: User) {
  await SecureStore.setItemAsync(accountKey, JSON.stringify({
    token, user: { id: user.id, email: user.email },
  }));
}

export async function clearAccount() {
  await SecureStore.deleteItemAsync(accountKey);
}
