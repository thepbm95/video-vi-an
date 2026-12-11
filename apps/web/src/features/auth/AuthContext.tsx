"use client";

import React, { createContext, useContext, useEffect, useState, useCallback } from "react";
import {
  getSession,
  login as apiLogin,
  logout as apiLogout,
  subscribeUnauthorized,
  type SessionOut,
  type LoginIn,
} from "@/lib/api";
import LoginForm from "./LoginForm";
import { RefreshCw, AlertTriangle } from "lucide-react";

interface AuthContextType {
  session: SessionOut | null;
  loading: boolean;
  error: string | null;
  login: (payload: LoginIn) => Promise<SessionOut>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<SessionOut | null>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<SessionOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refreshSession = useCallback(async () => {
    try {
      const data = await getSession();
      setSession(data);
      setError(null);
      return data;
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Không thể kết nối máy chủ backend Vị An"
      );
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    const unsubscribe = subscribeUnauthorized(() => {
      setSession((prev) => (prev ? { ...prev, authenticated: false } : null));
    });
    return unsubscribe;
  }, []);

  const handleLogin = async (payload: LoginIn) => {
    const result = await apiLogin(payload);
    setSession(result);
    setError(null);
    return result;
  };

  const handleLogout = async () => {
    try {
      await apiLogout();
    } finally {
      setSession((prev) =>
        prev
          ? {
              ...prev,
              authenticated: false,
              display_name: null,
              user_id: null,
              csrf_token: null,
            }
          : { authenticated: false }
      );
    }
  };

  return (
    <AuthContext.Provider
      value={{
        session,
        loading,
        error,
        login: handleLogin,
        logout: handleLogout,
        refreshSession,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}

/** Like useAuth but returns null outside an AuthProvider (e.g. in isolated component tests). */
export function useOptionalAuth(): AuthContextType | null {
  return useContext(AuthContext) ?? null;
}

export function AuthGate({ children }: { children: React.ReactNode }) {
  const { session, loading, error, refreshSession } = useAuth();

  if (loading) {
    return (
      <div className="min-h-[50vh] flex flex-col items-center justify-center space-y-4">
        <RefreshCw className="w-8 h-8 animate-spin text-orange-500" />
        <p className="text-sm text-slate-400">Đang kiểm tra phiên làm việc Vị An Studio...</p>
      </div>
    );
  }

  if (error && !session) {
    return (
      <div
        role="alert"
        className="max-w-md mx-auto my-12 p-6 rounded-2xl bg-red-950/40 border border-red-800/60 text-center space-y-4"
      >
        <div className="w-12 h-12 rounded-full bg-red-500/20 text-red-400 flex items-center justify-center mx-auto">
          <AlertTriangle className="w-6 h-6" />
        </div>
        <h2 className="text-lg font-semibold text-red-100">Không thể kết nối máy chủ</h2>
        <p className="text-sm text-red-300">{error}</p>
        <button
          onClick={() => {
            refreshSession();
          }}
          className="px-4 py-2 bg-orange-600 hover:bg-orange-500 text-white rounded-lg text-sm font-medium transition-colors"
        >
          Thử kết nối lại
        </button>
      </div>
    );
  }

  if (!session?.authenticated) {
    return <LoginForm sessionInfo={session} />;
  }

  return <>{children}</>;
}
