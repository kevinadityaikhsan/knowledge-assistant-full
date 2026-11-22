"use client";

import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { api, endSession, onSessionEnded, post, refreshAccessToken, setAccessToken } from "@/lib/api";
import type { LoginResponse, Me, User } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

type Status = "loading" | "signed-in" | "signed-out";

interface AuthContextValue {
  status: Status;
  login: (email: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function sessionCache(): QueryClient {
  return new QueryClient({ defaultOptions: { queries: { staleTime: 10_000, retry: 1 } } });
}

/** Holds the session and its query cache. Each sign-in and sign-out starts a new cache, so a
 * request that finishes after a session ends writes into a discarded one. */
export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [queryClient, setQueryClient] = useState(sessionCache);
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
      setQueryClient(sessionCache());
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
    setQueryClient(sessionCache());
    setStatus("signed-in");
    return response.user;
  }, []);

  const logout = useCallback(async () => {
    await endSession();
    queryClient.clear();
    setQueryClient(sessionCache());
    setStatus("signed-out");
  }, [queryClient]);

  return <QueryClientProvider client={queryClient}>
    <AuthContext value={{ status, login, logout }}>{children}</AuthContext>
  </QueryClientProvider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}

export function useMe() {
  const { status } = useAuth();
  return useQuery({
    queryKey: queryKeys.me,
    queryFn: () => api<Me>("/me"),
    enabled: status === "signed-in",
  });
}
