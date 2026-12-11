"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Mic, Ban, CheckCircle2, Upload } from "lucide-react";
import {
  listVoices,
  registerVoice,
  uploadVoiceSample,
  activateVoice,
  deactivateVoice,
  type JobOut,
  type VoiceOut,
} from "@/lib/api";
import { getVoiceMimeType, ACCEPTED_VOICE_EXTENSIONS } from "@/lib/audioTypes";

type Provider = "manual" | "gemini";

const PROVIDER_LABEL: Record<string, string> = {
  manual: "Nhập tay (chủ thu âm)",
  gemini: "Gemini (tuỳ chọn)",
};

function errorText(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

export default function VoicesSection() {
  const [voices, setVoices] = useState<VoiceOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [sampleJobs, setSampleJobs] = useState<Record<string, JobOut>>({});

  const [provider, setProvider] = useState<Provider>("manual");
  const [voiceId, setVoiceId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const rows = await listVoices();
      setVoices(rows ?? []);
      setLoadError(null);
    } catch (err) {
      setLoadError(errorText(err, "Không thể tải danh sách giọng đọc"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    setMessage(null);
    setErrorMsg(null);
    const voice = voiceId.trim();
    const name = displayName.trim();
    if (!voice || !name) {
      setErrorMsg("Hãy nhập mã giọng và tên hiển thị.");
      return;
    }
    setBusy(true);
    try {
      await registerVoice({ provider, voice, display_name: name, language: "vi" });
      setMessage("Đã đăng ký giọng. Tải mẫu nghe thử rồi kích hoạt để dùng.");
      setVoiceId("");
      setDisplayName("");
      await load();
    } catch (err) {
      setErrorMsg(errorText(err, "Không thể đăng ký giọng"));
    } finally {
      setBusy(false);
    }
  };

  const handleSample = async (voice: VoiceOut, file: File | undefined) => {
    if (!file) return;
    setMessage(null);
    setErrorMsg(null);
    if (!getVoiceMimeType(file)) {
      setErrorMsg(
        `Định dạng tệp không được hỗ trợ. Chấp nhận: ${ACCEPTED_VOICE_EXTENSIONS.join(", ")}.`
      );
      return;
    }
    try {
      const job = await uploadVoiceSample(voice.id, file);
      setSampleJobs((prev) => ({ ...prev, [voice.id]: job }));
    } catch (err) {
      setErrorMsg(errorText(err, "Không thể tải mẫu giọng"));
    }
  };

  const handleToggle = async (voice: VoiceOut, activate: boolean) => {
    setMessage(null);
    setErrorMsg(null);
    try {
      if (activate) {
        await activateVoice(voice.id);
        setMessage(`Đã kích hoạt giọng "${voice.display_name}".`);
      } else {
        await deactivateVoice(voice.id);
        setMessage(`Đã ngừng dùng giọng "${voice.display_name}".`);
      }
      await load();
    } catch (err) {
      setErrorMsg(
        errorText(err, activate ? "Không thể kích hoạt giọng" : "Không thể ngừng dùng giọng")
      );
    }
  };

  return (
    <section
      aria-label="Giọng đọc"
      className="p-6 rounded-2xl border border-slate-800 space-y-4"
    >
      <div className="flex items-center justify-between">
        <h2 className="text-base font-bold text-white flex items-center gap-2">
          <Mic className="w-5 h-5 text-orange-400" />
          <span>Giọng đọc ({voices.length})</span>
        </h2>
        <span className="text-xs text-slate-400">Tuỳ chọn</span>
      </div>

      <p className="text-xs text-slate-400 leading-relaxed">
        Mặc định là giọng nhập tay: chủ quán tự thu âm lời đọc rồi tải lên khi dựng bản nháp. Gemini
        chỉ là lựa chọn thêm, không bắt buộc.
      </p>

      {message && (
        <p role="status" className="text-xs text-emerald-300">
          {message}
        </p>
      )}
      {errorMsg && (
        <p role="alert" className="text-xs text-red-300">
          {errorMsg}
        </p>
      )}
      {loadError && (
        <p role="alert" className="text-xs text-red-300">
          {loadError}
        </p>
      )}

      {!loading && !loadError && voices.length === 0 && (
        <p className="text-xs text-slate-500">
          Chưa có giọng nào. Đăng ký một giọng bên dưới, tải mẫu nghe thử rồi kích hoạt.
        </p>
      )}

      <div className="space-y-3">
        {voices.map((voice) => {
          const job = sampleJobs[voice.id];
          return (
            <div
              key={voice.id}
              data-voice-card
              className="p-4 rounded-xl bg-slate-900 border border-slate-800 space-y-3"
            >
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div className="space-y-1">
                  <h3 className="text-sm font-bold text-white flex items-center gap-2 flex-wrap">
                    <span>{voice.display_name}</span>
                    {voice.active ? (
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                        Đang dùng
                      </span>
                    ) : (
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-800 text-slate-400 border border-slate-700">
                        Chưa kích hoạt
                      </span>
                    )}
                  </h3>
                  <p className="text-xs text-slate-400">
                    {PROVIDER_LABEL[voice.provider] ?? voice.provider}
                    {" · mã "}
                    <span className="font-mono">{voice.voice}</span>
                  </p>
                </div>

                <div className="flex items-center gap-2.5 shrink-0">
                  {voice.active ? (
                    <button
                      type="button"
                      onClick={() => handleToggle(voice, false)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-red-950 hover:text-red-300 text-slate-300 border border-slate-700"
                    >
                      <Ban className="w-3.5 h-3.5" />
                      <span>Ngừng dùng</span>
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={!voice.has_sample}
                      title={
                        voice.has_sample
                          ? "Nghe mẫu rồi kích hoạt giọng này"
                          : "Cần tải mẫu nghe thử trước khi kích hoạt"
                      }
                      onClick={() => voice.has_sample && handleToggle(voice, true)}
                      className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold ${
                        voice.has_sample
                          ? "bg-orange-600 hover:bg-orange-500 text-white"
                          : "bg-slate-800 text-slate-500 cursor-not-allowed border border-slate-700/60"
                      }`}
                    >
                      Kích hoạt
                    </button>
                  )}
                </div>
              </div>

              {voice.has_sample && voice.sample_url && (
                <audio controls preload="none" src={voice.sample_url} className="w-full max-w-md h-9" />
              )}

              <div className="space-y-1">
                <label
                  htmlFor={`voice-sample-${voice.id}`}
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400"
                >
                  <Upload className="w-3.5 h-3.5" />
                  <span>Tải mẫu nghe thử</span>
                </label>
                <input
                  id={`voice-sample-${voice.id}`}
                  type="file"
                  accept={ACCEPTED_VOICE_EXTENSIONS.join(",")}
                  onChange={(e) => {
                    handleSample(voice, e.target.files?.[0]);
                    e.target.value = "";
                  }}
                  className="block w-full text-xs text-slate-300"
                />
                {voice.has_sample === false && !job && (
                  <p className="text-[11px] text-slate-500">
                    Chưa có mẫu. Tải mẫu rồi kích hoạt lại sau khi xử lý xong.
                  </p>
                )}
                {job && (
                  <p className="text-[11px] text-emerald-300 flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    <span>
                      Đã nhận file mẫu, đang xử lý.{" "}
                      <Link
                        href={`/jobs/${job.id}`}
                        className="text-orange-400 underline hover:text-orange-300"
                      >
                        Xem tiến độ
                      </Link>
                      . Xong thì kích hoạt lại giọng.
                    </span>
                  </p>
                )}
              </div>
            </div>
          );
        })}
      </div>

      <form
        onSubmit={handleRegister}
        aria-label="Đăng ký giọng mới"
        className="p-4 rounded-xl bg-slate-900 border border-slate-800 space-y-3"
      >
        <h3 className="text-sm font-bold text-white">Đăng ký giọng mới</h3>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="space-y-1">
            <label htmlFor="voice-provider" className="block text-xs font-medium text-slate-400">
              Nguồn giọng
            </label>
            <select
              id="voice-provider"
              value={provider}
              onChange={(e) => setProvider(e.target.value as Provider)}
              className="w-full px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs"
            >
              <option value="manual">Nhập tay: chủ thu âm (mặc định)</option>
              <option value="gemini">Gemini (tuỳ chọn)</option>
            </select>
          </div>
          <div className="space-y-1">
            <label htmlFor="voice-code" className="block text-xs font-medium text-slate-400">
              Mã giọng
            </label>
            <input
              id="voice-code"
              type="text"
              maxLength={128}
              value={voiceId}
              onChange={(e) => setVoiceId(e.target.value)}
              placeholder="Ví dụ: chu-quan"
              className="w-full px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs focus:outline-none focus:border-orange-500"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="voice-name" className="block text-xs font-medium text-slate-400">
              Tên hiển thị
            </label>
            <input
              id="voice-name"
              type="text"
              maxLength={120}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="Ví dụ: Giọng chủ quán"
              className="w-full px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs focus:outline-none focus:border-orange-500"
            />
          </div>
        </div>
        <div className="flex justify-end">
          <button
            type="submit"
            disabled={busy}
            className="px-4 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 disabled:opacity-60 text-white text-xs font-bold"
          >
            Đăng ký giọng
          </button>
        </div>
      </form>
    </section>
  );
}
