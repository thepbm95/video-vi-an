"use client";

import React, { useState } from "react";
import { SlidersHorizontal, VolumeX, CheckCircle2 } from "lucide-react";
import { validateSettings, updateSettings, type SettingsOut } from "@/lib/api";

interface Props {
  settings: SettingsOut;
  onSaved?: (settings: SettingsOut) => void;
}

// The only keys the running system reads from the settings table (apps/api app_settings.EDITABLE).
const EDITABLE_KEYS = ["tiktok_channel_url"] as const;
const AUDIO_KEYS = ["render_source_audio", "render_allow_silent"] as const;
// The AI source is chosen in its own block (AiProviderSection), so its keys are not listed again here.
const AI_KEYS = ["ai_provider", "ai_provider_label", "ai_provider_experimental"] as const;
const HIDDEN_READONLY_KEYS = new Set<string>([...EDITABLE_KEYS, ...AUDIO_KEYS, ...AI_KEYS]);

function formatValue(value: unknown): string {
  if (Array.isArray(value)) return value.length ? value.join(", ") : "(trống)";
  if (typeof value === "boolean") return value ? "có" : "không";
  if (value === null || value === undefined || value === "") return "(trống)";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export default function SystemSettingsSection({ settings, onSaved }: Props) {
  const effective = (settings.effective ?? {}) as Record<string, unknown>;
  const initialUrl = typeof effective.tiktok_channel_url === "string" ? effective.tiktok_channel_url : "";

  const [channelUrl, setChannelUrl] = useState(initialUrl);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const canEdit = (key: string) => (settings.editable ?? []).includes(key);

  const readonlyEntries = Object.entries(effective).filter(
    ([key]) => !HIDDEN_READONLY_KEYS.has(key)
  );
  const hasAudio = AUDIO_KEYS.some((key) => key in effective);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setMessage(null);
    setError(null);
    setFieldErrors({});

    const values: Record<string, unknown> = {};
    if (canEdit("tiktok_channel_url") && channelUrl.trim() !== initialUrl) {
      values.tiktok_channel_url = channelUrl.trim();
    }
    if (Object.keys(values).length === 0) {
      setMessage("Chưa có thay đổi nào để lưu.");
      return;
    }

    setBusy(true);
    try {
      const check = await validateSettings({ values });
      if (!check.valid) {
        const next: Record<string, string> = {};
        for (const item of check.errors) next[item.key] = item.message;
        setFieldErrors(next);
        return;
      }
      const saved = await updateSettings({ values: check.normalized });
      setMessage("Đã lưu cài đặt.");
      onSaved?.(saved);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Không thể lưu cài đặt");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      aria-label="Cài đặt hệ thống"
      className="p-6 rounded-2xl border border-slate-800 space-y-4"
    >
      <h2 className="text-base font-bold text-white flex items-center gap-2">
        <SlidersHorizontal className="w-5 h-5 text-orange-400" />
        <span>Cài đặt hệ thống</span>
      </h2>
      <p className="text-xs text-slate-400 leading-relaxed">
        Chỉ thiết lập dưới đây được hệ thống áp dụng khi chạy. Các thiết lập còn lại chỉ để xem.
      </p>

      <form onSubmit={handleSave} className="space-y-3" aria-label="Thiết lập sửa được">
        <div className="space-y-1">
          <label htmlFor="setting-channel" className="block text-xs font-medium text-slate-400">
            Kênh TikTok (địa chỉ)
          </label>
          <input
            id="setting-channel"
            type="text"
            disabled={!canEdit("tiktok_channel_url")}
            value={channelUrl}
            onChange={(e) => setChannelUrl(e.target.value)}
            placeholder="https://www.tiktok.com/@tên-kênh"
            className="w-full px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs focus:outline-none focus:border-orange-500"
          />
          {fieldErrors.tiktok_channel_url && (
            <p role="alert" className="text-xs text-red-300">
              {fieldErrors.tiktok_channel_url}
            </p>
          )}
        </div>

        {error && (
          <p role="alert" className="text-xs text-red-300">
            {error}
          </p>
        )}
        {message && (
          <p role="status" className="text-xs text-emerald-300 flex items-center gap-1.5">
            {message.startsWith("Đã lưu") && <CheckCircle2 className="w-4 h-4" />}
            <span>{message}</span>
          </p>
        )}

        <div className="flex justify-end">
          <button
            type="submit"
            disabled={busy}
            className="px-4 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 disabled:opacity-[0.48] text-white text-xs font-bold"
          >
            Lưu cài đặt
          </button>
        </div>
      </form>

      {hasAudio && (
        <section
          aria-label="Chế độ âm thanh"
          className="p-4 rounded-xl bg-slate-900 border border-slate-800 space-y-2"
        >
          <h3 className="text-sm font-bold text-white flex items-center gap-2">
            <VolumeX className="w-4 h-4 text-orange-400" />
            <span>Chế độ âm thanh hiện hành (chỉ đọc)</span>
          </h3>
          <div className="text-xs text-slate-300 space-y-1">
            {"render_source_audio" in effective && (
              <p className="flex items-center gap-2">
                <span className="text-slate-500">Âm thanh gốc của clip:</span>
                <span className="font-mono">{formatValue(effective.render_source_audio)}</span>
              </p>
            )}
            {"render_allow_silent" in effective && (
              <p>Cho phép xuất không nhạc: {formatValue(effective.render_allow_silent)}</p>
            )}
          </div>
          <p className="text-xs text-slate-400">Video xuất không nhạc; thêm nhạc trend lúc đăng.</p>
        </section>
      )}

      {readonlyEntries.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-sm font-bold text-white">Thiết lập chỉ đọc</h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            {readonlyEntries.map(([key, value]) => (
              <div
                key={key}
                data-readonly-key
                className="p-3 rounded-lg bg-slate-900 border border-slate-800 text-xs space-y-0.5"
              >
                <span className="font-mono text-slate-400 block">{key}</span>
                <span className="text-slate-200 break-all block">{formatValue(value)}</span>
                <span className="text-xs text-slate-500 block">
                  chỉ đọc: đặt trong tệp cấu hình của máy, không sửa tại đây
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
