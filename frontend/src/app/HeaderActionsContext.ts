import { createContext, useContext, type ReactNode } from 'react';

export interface HeaderActionsContextValue {
  actions: ReactNode;
  setActions: (node: ReactNode) => void;
}

/**
 * Allows the active match route to place match-scoped utility actions (Alerts, Share)
 * directly in the global sticky header instead of adding an extra toolbar row above tabs.
 */
export const HeaderActionsContext = createContext<HeaderActionsContextValue>({
  actions: null,
  setActions: () => undefined,
});

export function useHeaderActions() {
  return useContext(HeaderActionsContext);
}
