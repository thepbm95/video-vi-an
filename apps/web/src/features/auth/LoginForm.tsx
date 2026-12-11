"use client";

import React, { useState } from "react";
import { useAuth } from "./AuthContext";
import { login as apiLogin, type SessionOut } from "@/lib/api";
import { Sparkles, LogIn, RefreshCw, AlertTriangle } from "lucide-react";

interface LoginFormProps {
  sessionInfo?: SessionOut | null;
  onLoginSuccess?: (session: SessionOut) => void;
}

export default function LoginForm({ sessionInfo, onLoginSuccess }: LoginFormProps) {
  let authLogin: typeof apiLogin;
  try {
    const auth = useAuth();
    authLogin = auth.login;
  } catch {
    authLogin = apiLogin;
  }

  const [displayName, setDisplayName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);


  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedName = displayName.trim();
    if (!trimmedName) return;

    setSubmitting(true);
    setErrorMessage(null);

    try {
      const result = await authLogin({ display_name: trimmedName });
      if (onLoginSuccess) {
        onLoginSuccess(result);
      }
    } catch (err) {
      if (err instanceof Error) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage("Đăng nhập thất bại. Vui lòng kiểm tra lại kết nối.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="w-full max-w-md mx-auto my-8 sm:my-16">
      <div className="p-6 sm:p-8 rounded-2xl bg-slate-900/90 border border-slate-800 shadow-2xl backdrop-blur-md space-y-6">
        {/* Header */}
        <div className="text-center space-y-2">
          <div className="w-12 h-12 rounded-xl bg-gradient-to-tr from-amber-600 to-orange-500 flex items-center justify-center text-white shadow-lg shadow-orange-500/20 mx-auto">
            <Sparkles className="w-6 h-6" />
          </div>
          <h1 className="text-xl font-bold tracking-tight text-white">
            Đăng nhập Vị An Studio
          </h1>
          <p className="text-xs text-slate-400">
            Không gian làm việc nhân viên nhà hàng &bull; Tự động hóa video AI
          </p>
          <div className="pt-1 flex justify-center">
            <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 mr-1.5"></span>
              Chế độ máy cục bộ (Local)
            </span>
          </div>
        </div>

        {/* Error message */}
        {errorMessage && (
          <div
            role="alert"
            className="p-3.5 rounded-xl bg-red-950/60 border border-red-800/80 text-red-200 text-sm flex items-start gap-2.5 animate-in fade-in duration-200"
          >
            <AlertTriangle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
            <div className="flex-1 font-medium">{errorMessage}</div>
          </div>
        )}

        {/* Form */}
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label
              htmlFor="display_name"
              className="block text-xs font-semibold text-slate-300"
            >
              Tên hiển thị <span className="text-orange-400">*</span>
            </label>
            <input
              id="display_name"
              type="text"
              required
              maxLength={80}
              disabled={submitting}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="Ví dụ: Bếp trưởng A, Nhân viên B"
              className="w-full px-3.5 py-2.5 rounded-xl bg-slate-950 border border-slate-700 text-slate-100 placeholder-slate-500 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500/50 focus:border-orange-500 transition-colors disabled:opacity-[0.48]"
            />
            <p className="text-xs text-slate-400">
              Tên sẽ được lưu vào nhật ký kiểm duyệt và phê duyệt video.
            </p>
          </div>

          <button
            type="submit"
            disabled={submitting || !displayName.trim()}
            className="w-full flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl bg-gradient-to-r from-orange-600 to-amber-600 hover:from-orange-500 hover:to-amber-500 text-white font-medium text-sm shadow-lg shadow-orange-600/20 disabled:opacity-[0.48] disabled:cursor-not-allowed transition-all"
          >
            {submitting ? (
              <>
                <RefreshCw className="w-4 h-4 animate-spin" />
                <span>Đang kết nối...</span>
              </>
            ) : (
              <>
                <LogIn className="w-4 h-4" />
                <span>Bắt đầu làm việc</span>
              </>
            )}
          </button>
        </form>
      </div>
    </div>
  );
}
