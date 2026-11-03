"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { api, onSessionEnded, post, refreshAccessToken, setAccessToken } from "@/lib/api";
import type { LoginResponse, Me, User } from "@/lib/types";

type Status = "loading" | "signed-in" | "signed-out";

interface AuthContextValue {
  status: Status;
  login: (email: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const queryClient = useQueryClient();
  const signedIn = useRef(false);

  useEffect(() => {
    signedIn.current = status === "signed-in";
  }, [status]);

  // A session the API ends, such as an expired refresh cookie, signs the app out.
  useEffect(() => {
    onSessionEnded(() => {
      if (signedIn.current) toast.info("Your session has ended. Please log in again.");
      setAccessToken(null);
      queryClient.clear();
      setStatus("signed-out");
    });
    return () => onSessionEnded(null);
  }, [queryClient]);

  // A page load starts signed out in memory; the refresh cookie restores the session unless a login
  // already settled it. Without a connection the session can't be checked, so the login page shows.
  useEffect(() => {
    const settle = (ok: boolean) => setStatus((current) => (current === "loading" ? (ok ? "signed-in" : "signed-out") : current));
    refreshAccessToken().then(settle, () => settle(false));
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const response = await post<LoginResponse>("/auth/login", { email, password });
    setAccessToken(response.access_token);
    setStatus("signed-in");
    return response.user;
  }, []);

  const logout = useCallback(async () => {
    await post("/auth/logout").catch(() => undefined);
    setAccessToken(null);
    queryClient.clear();
    setStatus("signed-out");
  }, [queryClient]);

  return <AuthContext value={{ status, login, logout }}>{children}</AuthContext>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}

export function useMe() {
  const { status } = useAuth();
  return useQuery({
    queryKey: ["me"],
    queryFn: () => api<Me>("/me"),
    enabled: status === "signed-in",
  });
}
