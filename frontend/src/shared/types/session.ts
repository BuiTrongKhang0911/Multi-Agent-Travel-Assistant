export type User = { id: string; email: string };
export type Session = { token: string | null; guest: string; user: User | null };
export type ApiSession = Pick<Session, 'token' | 'guest'>;
