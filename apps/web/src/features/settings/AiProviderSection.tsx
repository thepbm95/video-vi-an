"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, Clock, Sparkles, XCircle } from "lucide-react";
import { getAiHealth, updateSettings, validateSettings, type AiProviderName, type SettingsOut } from "@/lib/api";
import {
  AI_LOCK_TEXT,
  AI_PROVIDER_OPTIONS,
  CHECK_CONNECTION_LABEL,
  DEFAULT_AI_PROVIDER,
  EXPERIMENTAL_TAG,
  countAiJobsInFlight,
  healthView,
  providerFromSettings,
  resetAiProviderCache,
  type AiProviderInfo,
} from "@/lib/aiProvider";
import { friendlyError } from "@/lib/labels";

interface Props {
  settings: SettingsOut;
  onSaved?: (settings: SettingsOut) => void;
}

const SAVE_FAILED = "Chưa đổi được nguồn AI. Thử lại sau ít phút.";
const POLL_MS = 10_000;

/** "Claude", "Codex · thử nghiệm". */
const optionLabel = (info: AiProviderInfo): string => (info.experimental ? `${info.label} · ${EXPERIMENTAL_TAG}` : info.label);

const optionHint = (info: AiProviderInfo): string => (info.experimental ? "Bản dùng thử, có thể chưa ổn định." : "Nguồn mặc định.");

// Only an answer from the server (it carries a status) may speak for itself; a dropped connection
// ("Failed to fetch") must never reach staff as raw text.
function saveError(err: unknown): string {
  const fromServer = typeof err === "object" && err !== null && typeof (err as { status?: unknown }).status === "number";
  return fromServer ? friendlyError(err, SAVE_FAILED).text : SAVE_FAILED;
}

/**
 * Cài đặt > "Nguồn AI viết kịch bản": which AI writes and revises scripts (Claude, or Codex / Antigravity on trial),
 * saved as the `ai_provider` setting, with "Kiểm tra kết nối". The choice is locked while an AI job is in
 * flight (the server reads the setting when each job starts), and asked again just before saving.
 */
export default function AiProviderSection({ settings, onSaved }: Props) {
  const current = providerFromSettings(settings);
  const known = AI_PROVIDER_OPTIONS.some((option) => option.name === current.name);
  const currentName = known ? current.name : DEFAULT_AI_PROVIDER.name;
  const canEdit = (settings.editable ?? []).includes("ai_provider");

  const [draft, setDraft] = useState<string>(currentName);
  const [inFlight, setInFlight] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<ReturnType<typeof healthView> | null>(null);
  const alive = useRef(true);

  // The saved provider changed under us (saved here, or the page reloaded the settings): follow it.
  useEffect(() => {
    setDraft(currentName);
  }, [currentName]);

  const refreshJobs = useCallback(async (): Promise<number | null> => {
    try {
      const count = await countAiJobsInFlight();
      if (alive.current) setInFlight(count);
      return count;
    } catch {
      // Cannot ask: do not guess that a job is running (the server is the last guard anyway).
      if (alive.current) setInFlight(null);
      return null;
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    void refreshJobs();
    const timer = setInterval(() => {
      if (document.visibilityState !== "hidden") void refreshJobs();
    }, POLL_MS);
    return () => {
      alive.current = false;
      clearInterval(timer);
    };
  }, [refreshJobs]);

  const locked = (inFlight ?? 0) > 0;
  const disabled = locked || !canEdit || busy;
  const changed = draft !== currentName;
  const draftInfo = AI_PROVIDER_OPTIONS.find((option) => option.name === draft) ?? DEFAULT_AI_PROVIDER;

  const choose = (name: string) => {
    setDraft(name);
    setResult(null);
    setMessage(null);
    setError(null);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!changed || disabled) return;
    setMessage(null);
    setError(null);
    setBusy(true);
    try {
      // Ask again: a job may have started since the page looked.
      const count = await refreshJobs();
      if (count !== null && count > 0) return;
      const check = await validateSettings({ values: { ai_provider: draft } });
      if (!check.valid) {
        setError(SAVE_FAILED);
        return;
      }
      const saved = await updateSettings({ values: check.normalized });
      resetAiProviderCache();
      setMessage(`Đã đổi nguồn AI sang ${draftInfo.label}.`);
      onSaved?.(saved);
    } catch (err) {
      setError(saveError(err));
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const handleCheck = async () => {
    const info = draftInfo;
    setChecking(true);
    setResult(null);
    try {
      const health = await getAiHealth(info.name as AiProviderName);
      if (alive.current) setResult(healthView(health));
    } catch {
      // Not even the studio's server answered: say it in the same plain words as a failed check.
      if (alive.current) setResult(healthView({ label: info.label, experimental: info.experimental, ok: false, detail: "" }));
    } finally {
      if (alive.current) setChecking(false);
    }
  };

  return (
    <section
      id="ai-source"
      aria-label="Nguồn AI viết kịch bản"
      className="p-6 rounded-2xl bg-ed-panel border border-ed-line text-ed-text space-y-4"
    >
      <h2 className="text-base font-bold text-ed-text flex items-center gap-2">
        <Sparkles className="w-5 h-5 text-ed-accent" aria-hidden />
        <span>Nguồn AI viết kịch bản</span>
      </h2>
      <p className="text-xs text-ed-muted leading-relaxed">
        Chọn AI dùng để viết kịch bản và sửa theo góp ý. Đổi nguồn xong, các lần viết sau sẽ dùng AI mới; kịch bản đã viết giữ nguyên.
      </p>

      <form onSubmit={handleSave} className="space-y-3" aria-label="Chọn nguồn AI">
        <div role="radiogroup" aria-label="Nguồn AI viết kịch bản" className="grid grid-cols-1 sm:grid-cols-3 gap-2">
          {AI_PROVIDER_OPTIONS.map((option) => {
            const selected = draft === option.name;
            return (
              <label
                key={option.name}
                className={`flex items-start gap-2.5 p-3 rounded-xl border text-xs ${
                  selected ? "bg-ed-sel border-ed-accent" : "bg-ed-sub border-ed-line2"
                } ${disabled ? "opacity-60 cursor-not-allowed" : "cursor-pointer hover:border-ed-accent"}`}
              >
                <input
                  type="radio"
                  name="ai-provider"
                  value={option.name}
                  aria-label={optionLabel(option)}
                  checked={selected}
                  disabled={disabled}
                  onChange={() => choose(option.name)}
                  className="mt-0.5 accent-ed-accent"
                />
                <span className="space-y-0.5">
                  <span className="block text-sm font-semibold text-ed-text">
                    {optionLabel(option)}
                    {option.name === currentName && (
                      <span className="ml-2 text-xs font-bold px-2 py-0.5 rounded-full bg-ed-brand text-ed-text align-middle">Đang dùng</span>
                    )}
                  </span>
                  <span className="block text-ed-muted">{optionHint(option)}</span>
                </span>
              </label>
            );
          })}
        </div>

        {locked && (
          <p role="status" className="text-xs text-ed-warn flex items-center gap-1.5">
            <Clock className="w-4 h-4 shrink-0" aria-hidden />
            <span>{AI_LOCK_TEXT}</span>
          </p>
        )}
        {error && (
          <p role="alert" className="text-xs text-ed-bad">
            {error}
          </p>
        )}
        {message && (
          <p role="status" className="text-xs text-ed-ok flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4" aria-hidden />
            <span>{message}</span>
          </p>
        )}

        <div className="flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            onClick={() => void handleCheck()}
            disabled={checking}
            className="px-4 py-2 rounded-xl bg-ed-sub border border-ed-line2 text-ed-accent hover:border-ed-accent disabled:opacity-[0.48] text-xs font-bold"
          >
            {checking ? "Đang kiểm tra…" : CHECK_CONNECTION_LABEL}
          </button>
          <button
            type="submit"
            disabled={!changed || disabled}
            className="px-4 py-2 rounded-xl bg-ed-primary hover:brightness-110 disabled:opacity-[0.48] disabled:text-ed-text disabled:cursor-not-allowed text-ed-text text-xs font-bold"
          >
            Lưu nguồn AI
          </button>
        </div>
      </form>

      {result && (
        <div
          data-testid="ai-health"
          data-ok={result.ok ? "true" : "false"}
          role="status"
          className={`p-3 rounded-xl bg-ed-sub border text-xs space-y-1 ${result.ok ? "border-ed-ok" : "border-ed-bad"}`}
        >
          <p className={`text-sm font-bold flex items-center gap-1.5 ${result.ok ? "text-ed-ok" : "text-ed-bad"}`}>
            {result.ok ? <CheckCircle2 className="w-4 h-4" aria-hidden /> : <XCircle className="w-4 h-4" aria-hidden />}
            <span>{result.title}</span>
          </p>
          <p className="text-ed-text">{result.detail}</p>
          {result.note && <p className="mt-1.5 text-ed-accent">{result.note}</p>}
        </div>
      )}
    </section>
  );
}
