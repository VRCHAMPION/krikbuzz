import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  fetchMe,
  login as loginRequest,
  signup as signupRequest,
  type AuthResponse,
  type User,
} from '@/lib/api/auth';
import { setUnauthorizedHandler } from '@/lib/api/client';
import { AuthContext, type AuthContextValue, type AuthStatus } from './AuthContext';
import { clearToken, loadToken, saveToken } from './storage';

interface Session {
  status: AuthStatus;
  user: User | null;
  token: string | null;
}

const SIGNED_OUT: Session = { status: 'anonymous', user: null, token: null };

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session>(() => {
    const token = loadToken();
    return token ? { status: 'loading', user: null, token } : SIGNED_OUT;
  });

  const signOut = useCallback(() => {
    clearToken();
    setSession(SIGNED_OUT);
  }, []);

  // The server refusing our token (expired, invalid, disabled account) ends the session.
  useEffect(() => {
    setUnauthorizedHandler(signOut);
    return () => setUnauthorizedHandler(null);
  }, [signOut]);

  // Restore a stored session: the user profile is always re-read from the server.
  useEffect(() => {
    const token = loadToken();
    if (!token) return;
    const controller = new AbortController();
    fetchMe(token, controller.signal)
      .then(({ user }) => setSession({ status: 'authenticated', user, token }))
      .catch(() => {
        // A refused token was already cleared by the 401 handler. Any other failure (offline)
        // leaves the token stored but shows the signed-out view until the next attempt.
        if (!controller.signal.aborted) setSession((s) => ({ ...s, status: 'anonymous' }));
      });
    return () => controller.abort();
  }, []);

  const accept = useCallback(({ token, user }: AuthResponse) => {
    saveToken(token);
    setSession({ status: 'authenticated', user, token });
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      ...session,
      signup: async (input) => accept(await signupRequest(input)),
      login: async (input) => accept(await loginRequest(input)),
      logout: signOut,
    }),
    [session, accept, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
