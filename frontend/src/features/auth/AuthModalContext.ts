import { createContext, useContext } from 'react';
import type { AuthModalMode } from '@/features/auth/AuthModal';

export interface AuthModalContextValue {
  openAuthModal: (mode?: AuthModalMode) => void;
}

export const AuthModalContext = createContext<AuthModalContextValue>({
  openAuthModal: () => undefined,
});

export function useAuthModal() {
  return useContext(AuthModalContext);
}
