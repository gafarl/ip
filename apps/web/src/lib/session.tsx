"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { ApiError, api, setDevEmployeeCode, type Me } from "@/lib/api";

type SessionState =
  | { status: "loading" }
  | { status: "signed-out"; error?: ApiError }
  | { status: "signed-in"; me: Me }
  | { status: "error"; error: ApiError };

type SessionContextValue = {
  state: SessionState;
  refresh: () => Promise<void>;
  signOut: () => void;
  can: (permission: string) => boolean;
};

const SessionContext = createContext<SessionContextValue | null>(null);

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<SessionState>({ status: "loading" });

  const refresh = useCallback(async () => {
    setState({ status: "loading" });
    try {
      const { data } = await api<Me>("/me");
      setState({ status: "signed-in", me: data });
    } catch (error) {
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
        setState({ status: "signed-out", error: error.status === 403 ? error : undefined });
      } else if (error instanceof ApiError) {
        setState({ status: "error", error });
      } else {
        throw error;
      }
    }
  }, []);

  const signOut = useCallback(() => {
    setDevEmployeeCode(null);
    setState({ status: "signed-out" });
  }, []);

  useEffect(() => {
    // Customer confirmation pages never look up a staff session (ADR 0008).
    if (window.location.pathname.startsWith("/confirm/")) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setState({ status: "signed-out" });
      return;
    }
    // Initial session load on mount; refresh() sets state from the API response.
    void refresh();
  }, [refresh]);

  const value = useMemo<SessionContextValue>(() => {
    const permissions = new Set(state.status === "signed-in" ? state.me.permissions : []);
    return { state, refresh, signOut, can: (p) => permissions.has(p) };
  }, [state, refresh, signOut]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside <SessionProvider>");
  return ctx;
}
