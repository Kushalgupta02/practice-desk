"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  apiFetch,
  AuthResponse,
  ClientWorkspace,
  FirmMembership,
  UserSummary,
} from "./api";

interface AuthContextValue {
  token: string | null;
  user: UserSummary | null;
  firms: FirmMembership[];
  activeFirm: FirmMembership | null;
  workspaces: ClientWorkspace[];
  activeWorkspace: ClientWorkspace | null;
  loading: boolean;
  workspaceSwitchTick: number;
  setSessionFromAuth: (auth: AuthResponse) => void;
  selectFirm: (firmId: string) => void;
  selectWorkspace: (workspaceId: string) => void;
  refreshWorkspaces: () => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const TOKEN_KEY = "pd_token";
const FIRM_KEY = "pd_active_firm";
const WS_KEY = "pd_active_ws";

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserSummary | null>(null);
  const [firms, setFirms] = useState<FirmMembership[]>([]);
  const [activeFirmId, setActiveFirmId] = useState<string | null>(null);
  const [workspaces, setWorkspaces] = useState<ClientWorkspace[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [workspaceSwitchTick, setWorkspaceSwitchTick] = useState<number>(0);

  const loadWorkspaces = useCallback(async (tok: string, firmId: string | null) => {
    try {
      const qs = firmId ? `?firm_id=${encodeURIComponent(firmId)}` : "";
      const list = await apiFetch<ClientWorkspace[]>(`/clients${qs}`, tok);
      setWorkspaces(list);
      const savedWs = typeof window !== "undefined" ? localStorage.getItem(WS_KEY) : null;
      const validSaved = list.find((w) => w.id === savedWs);
      const nextId = validSaved ? validSaved.id : list[0]?.id || null;
      setActiveWorkspaceId(nextId);
      if (nextId && typeof window !== "undefined") {
        localStorage.setItem(WS_KEY, nextId);
      }
    } catch {
      setWorkspaces([]);
      setActiveWorkspaceId(null);
    }
  }, []);

  useEffect(() => {
    const boot = async () => {
      const storedToken = typeof window !== "undefined" ? localStorage.getItem(TOKEN_KEY) : null;
      if (!storedToken) {
        setLoading(false);
        return;
      }
      try {
        const me = await apiFetch<AuthResponse>("/auth/me", storedToken);
        setToken(storedToken);
        setUser(me.user);
        setFirms(me.firms);
        const savedFirm = localStorage.getItem(FIRM_KEY);
        const pickedFirm = me.firms.find((f) => f.firm_id === savedFirm) || me.firms[0] || null;
        const fid = pickedFirm?.firm_id || null;
        setActiveFirmId(fid);
        if (fid) {
          localStorage.setItem(FIRM_KEY, fid);
          await loadWorkspaces(storedToken, fid);
        }
      } catch {
        localStorage.removeItem(TOKEN_KEY);
        localStorage.removeItem(FIRM_KEY);
        localStorage.removeItem(WS_KEY);
      } finally {
        setLoading(false);
      }
    };
    boot();
  }, [loadWorkspaces]);

  const setSessionFromAuth = useCallback(
    (auth: AuthResponse) => {
      localStorage.setItem(TOKEN_KEY, auth.access_token);
      setToken(auth.access_token);
      setUser(auth.user);
      setFirms(auth.firms);
      const fid = auth.firms[0]?.firm_id || null;
      setActiveFirmId(fid);
      if (fid) {
        localStorage.setItem(FIRM_KEY, fid);
        void loadWorkspaces(auth.access_token, fid);
      } else {
        setWorkspaces([]);
        setActiveWorkspaceId(null);
      }
      setWorkspaceSwitchTick((t) => t + 1);
    },
    [loadWorkspaces]
  );

  const selectFirm = useCallback(
    (firmId: string) => {
      setActiveFirmId(firmId);
      localStorage.setItem(FIRM_KEY, firmId);
      localStorage.removeItem(WS_KEY);
      setActiveWorkspaceId(null);
      setWorkspaceSwitchTick((t) => t + 1);
      if (token) {
        void loadWorkspaces(token, firmId);
      }
    },
    [loadWorkspaces, token]
  );

  const selectWorkspace = useCallback((workspaceId: string) => {
    setActiveWorkspaceId(workspaceId);
    localStorage.setItem(WS_KEY, workspaceId);
    // Bump tick so Chat/Search clears prior workspace context immediately
    setWorkspaceSwitchTick((t) => t + 1);
  }, []);

  const refreshWorkspaces = useCallback(async () => {
    if (token && activeFirmId) {
      await loadWorkspaces(token, activeFirmId);
    }
  }, [activeFirmId, loadWorkspaces, token]);

  const logout = useCallback(() => {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(FIRM_KEY);
    localStorage.removeItem(WS_KEY);
    setToken(null);
    setUser(null);
    setFirms([]);
    setWorkspaces([]);
    setActiveFirmId(null);
    setActiveWorkspaceId(null);
    router.push("/login");
  }, [router]);

  const activeFirm = firms.find((f) => f.firm_id === activeFirmId) || firms[0] || null;
  const activeWorkspace = workspaces.find((w) => w.id === activeWorkspaceId) || null;

  return (
    <AuthContext.Provider
      value={{
        token,
        user,
        firms,
        activeFirm,
        workspaces,
        activeWorkspace,
        loading,
        workspaceSwitchTick,
        setSessionFromAuth,
        selectFirm,
        selectWorkspace,
        refreshWorkspaces,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
