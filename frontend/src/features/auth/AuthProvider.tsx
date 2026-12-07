import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { api, onAuthChange, refreshSession, setAccessToken } from "@/services/api";
import type { AuthResponse, User } from "@/types/api";
import { usePrefs } from "@/i18n/I18nProvider";

type Status = "loading" | "authenticated" | "anonymous";

interface AuthState {
  status: Status;
  user: User | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  setUser: (u: User | null) => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [user, setUserState] = useState<User | null>(null);
  const { setLang, setTheme } = usePrefs();

  const applyUser = useCallback(
    (u: User | null) => {
      setUserState(u);
      setStatus(u ? "authenticated" : "anonymous");
      if (u) {
        setLang(u.preferred_language);
        setTheme(u.theme);
      }
    },
    [setLang, setTheme],
  );

  useEffect(() => {
    // Restore the session from the refresh cookie on first load.
    refreshSession().then((auth) => applyUser(auth?.user ?? null));
    return onAuthChange((auth) => {
      if (!auth) applyUser(null);
    });
  }, [applyUser]);

  const login = useCallback(
    async (email: string, password: string) => {
      const auth = await api<AuthResponse>("/auth/login", {
        method: "POST",
        body: { email, password },
        auth: false,
      });
      setAccessToken(auth.access_token);
      applyUser(auth.user);
    },
    [applyUser],
  );

  const logout = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST", csrf: true, auth: false });
    } finally {
      setAccessToken(null);
      applyUser(null);
    }
  }, [applyUser]);

  const value = useMemo(
    () => ({ status, user, login, logout, setUser: applyUser }),
    [status, user, login, logout, applyUser],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
