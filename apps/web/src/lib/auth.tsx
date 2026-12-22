"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { fetchCurrentUser, fetchDemoPersonas, issueDemoToken } from "./api";
import type { DemoPersona, UserProfile } from "./types";

const TOKEN_STORAGE_KEY = "clearledger.access_token";
const DEFAULT_DEMO_PASSWORD = "try-clearledger";

interface AuthContextValue {
  token: string | null;
  user: UserProfile | null;
  personas: DemoPersona[];
  demoModeAvailable: boolean;
  loading: boolean;
  signIn: (username: string, password: string) => Promise<void>;
  quickSignIn: (username: string) => Promise<void>;
  signOut: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [personas, setPersonas] = useState<DemoPersona[]>([]);
  const [demoModeAvailable, setDemoModeAvailable] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;

    async function bootstrap() {
      try {
        const list = await fetchDemoPersonas();
        if (active) {
          setPersonas(list);
          setDemoModeAvailable(true);
        }
      } catch {
        if (active) {
          setPersonas([]);
          setDemoModeAvailable(false);
        }
      }

      const saved =
        typeof window !== "undefined"
          ? window.sessionStorage.getItem(TOKEN_STORAGE_KEY)
          : null;
      if (saved) {
        try {
          const profile = await fetchCurrentUser(saved);
          if (active) {
            setToken(saved);
            setUser(profile);
          }
        } catch {
          window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
        }
      }
      if (active) setLoading(false);
    }

    void bootstrap();
    return () => {
      active = false;
    };
  }, []);

  const signIn = useCallback(async (username: string, password: string) => {
    const res = await issueDemoToken(username, password);
    window.sessionStorage.setItem(TOKEN_STORAGE_KEY, res.access_token);
    setToken(res.access_token);
    setUser(res.user);
  }, []);

  const quickSignIn = useCallback(
    async (username: string) => {
      await signIn(username, DEFAULT_DEMO_PASSWORD);
    },
    [signIn],
  );

  const signOut = useCallback(() => {
    window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken(null);
    setUser(null);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      token,
      user,
      personas,
      demoModeAvailable,
      loading,
      signIn,
      quickSignIn,
      signOut,
    }),
    [token, user, personas, demoModeAvailable, loading, signIn, quickSignIn, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
