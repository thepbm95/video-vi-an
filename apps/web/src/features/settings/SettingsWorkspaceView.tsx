"use client";

import React, { useEffect, useState, useCallback } from "react";
import {
  getSettings,
  getMusicList,
  approveMusic,
  retireMusic,
  type SettingsOut,
  type MusicOut,
} from "@/lib/api";
import Link from "next/link";
import MusicUploadForm from "./MusicUploadForm";
import VoicesSection from "./VoicesSection";
import MenuSection from "./MenuSection";
import RestaurantInfoSection from "./RestaurantInfoSection";
import SystemSettingsSection from "./SystemSettingsSection";
import AiProviderSection from "./AiProviderSection";
import LessonsSection from "./LessonsSection";
import { useOptionalAuth } from "@/features/auth/AuthContext";
import {
  Settings,
  Music,
  FileCheck,
  Ban,
} from "lucide-react";
import { Spinner } from "@/components/Spinner";

export default function SettingsWorkspaceView() {
  const auth = useOptionalAuth();
  const [settings, setSettings] = useState<SettingsOut | null>(null);
  const [musicList, setMusicList] = useState<MusicOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  const [musicNotes, setMusicNotes] = useState<Record<string, string>>({});

  const fetchData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [settingsData, musicData] = await Promise.all([
        getSettings(),
        getMusicList(),
      ]);
      setSettings(settingsData);
      setMusicList(musicData || []);
      setMusicNotes((prev) => {
        const nextNotes = { ...prev };
        (musicData || []).forEach((m) => {
          if (nextNotes[m.id] === undefined && m.rights_note) {
            nextNotes[m.id] = m.rights_note;
          }
        });
        return nextNotes;
      });
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Không thể tải cấu hình hệ thống"
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // /settings#menu: the section exists only after loading.
  useEffect(() => {
    if (loading || typeof window === "undefined" || window.location.hash !== "#menu") return;
    document.getElementById("menu")?.scrollIntoView({ block: "start" });
  }, [loading]);

  // Music actions
  const handleApproveMusic = async (musicId: string, rightsNote: string) => {
    if (!rightsNote.trim()) return;
    setActionMessage(null);
    try {
      await approveMusic(musicId, { rights_note: rightsNote.trim() });
      setActionMessage("Đã kích hoạt nhạc nền vào kho phát hành");
      fetchData();
    } catch (err) {
      setActionMessage(
        err instanceof Error ? err.message : "Lỗi khi kích hoạt bản nhạc"
      );
    }
  };

  const handleRetireMusic = async (musicId: string) => {
    setActionMessage(null);
    try {
      await retireMusic(musicId);
      setActionMessage("Đã chuyển bản nhạc sang trạng thái ngừng dùng");
      fetchData();
    } catch (err) {
      setActionMessage(
        err instanceof Error ? err.message : "Lỗi khi ngừng dùng bản nhạc"
      );
    }
  };

  if (loading) {
    return <Spinner label="Đang tải cài đặt, danh mục nhạc và thương hiệu..." />;
  }

  if (error) {
    return (
      <div role="alert" className="p-8 rounded-2xl bg-red-950/40 border border-red-800 text-center max-w-lg mx-auto my-12">
        <p className="text-red-300 text-sm mb-4">{error}</p>
        <button
          onClick={fetchData}
          className="px-4 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold"
        >
          Thử lại
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-8 max-w-5xl mx-auto">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-black text-white tracking-tight flex items-center gap-2">
          <Settings className="w-6 h-6 text-orange-400" />
          <span>Cài đặt</span>
        </h1>
        <p className="text-sm text-slate-400 mt-1">Menu món, giọng đọc và nhạc dùng khi dựng video.</p>
      </div>

      {actionMessage && (
        <div className="p-4 rounded-xl border border-orange-500/30 text-orange-300 text-sm flex items-center justify-between">
          <span>{actionMessage}</span>
          <button onClick={() => setActionMessage(null)} className="text-slate-400 hover:text-white text-xs">
            Đóng
          </button>
        </div>
      )}

      <MenuSection reviewerName={auth?.session?.display_name ?? null} />

      <RestaurantInfoSection />

      <VoicesSection />

      {settings && <AiProviderSection settings={settings} onSaved={(saved) => setSettings(saved)} />}

      {/* Music Management & Copyright proof */}
      <section
        aria-label="Nhạc"
        className="p-6 rounded-2xl border border-slate-800 space-y-4"
      >
        <div className="flex items-center justify-between">
          <h2 className="text-base font-bold text-white flex items-center gap-2">
            <Music className="w-5 h-5 text-orange-400" />
            <span>Nhạc</span>
          </h2>
          <span className="text-xs text-slate-400">Tuỳ chọn</span>
        </div>

        <p className="text-xs text-slate-400 leading-relaxed">
          Nhạc là tuỳ chọn: video xuất không nhạc, nhân viên thêm nhạc trend lúc đăng. Nếu tải nhạc riêng lên, chỉ bản có ghi chú quyền sử dụng mới được kích hoạt.
        </p>

        <MusicUploadForm />

        {musicList.length === 0 && (
          <p className="text-xs text-slate-500">Chưa có bản nhạc nào trong kho.</p>
        )}

        <div className="space-y-3">
          {musicList.map((track) => {
            const isActive = track.status === "active";
            const currentNote =
              musicNotes[track.id] !== undefined
                ? musicNotes[track.id]
                : track.rights_note || "";
            const hasValidNote = Boolean(currentNote.trim());

            return (
              <div
                key={track.id}
                className="p-4 rounded-xl bg-slate-900 border border-slate-800 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4"
              >
                <div className="space-y-2 flex-1">
                  <h3 className="text-sm font-bold text-white flex items-center gap-2">
                    <span>{track.title}</span>
                    {isActive ? (
                      <span className="text-xs font-bold px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                        Đang kích hoạt
                      </span>
                    ) : track.status === "retired" ? (
                      <span className="text-xs font-bold px-2 py-0.5 rounded-full bg-slate-800 text-slate-500 border border-slate-700">
                        Đã ngừng dùng
                      </span>
                    ) : (
                      <span className="text-xs font-bold px-2 py-0.5 rounded-full bg-amber-500/10 text-amber-400 border border-amber-500/20">
                        Chờ duyệt
                      </span>
                    )}
                  </h3>

                  {isActive ? (
                    track.rights_note ? (
                      <p className="text-xs text-emerald-400 flex items-center gap-1.5">
                        <FileCheck className="w-3.5 h-3.5 shrink-0" />
                        <span>{track.rights_note}</span>
                      </p>
                    ) : null
                  ) : (
                    <div className="space-y-1">
                      <label
                        htmlFor={`rights-note-${track.id}`}
                        className="block text-xs font-medium text-slate-400"
                      >
                        Ghi chú quyền sử dụng {track.id}:
                      </label>
                      <input
                        id={`rights-note-${track.id}`}
                        type="text"
                        maxLength={2000}
                        placeholder="Nhập ghi chú bản quyền (tối đa 2000 ký tự)..."
                        value={currentNote}
                        onChange={(e) =>
                          setMusicNotes((prev) => ({
                            ...prev,
                            [track.id]: e.target.value,
                          }))
                        }
                        className="w-full max-w-md px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs focus:outline-none focus:border-orange-500"
                      />
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-2.5 shrink-0">
                  {/* Retire button for active tracks */}
                  {isActive && (
                    <button
                      type="button"
                      aria-label={`Ngừng dùng ${track.id}`}
                      onClick={() => handleRetireMusic(track.id)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-red-950 hover:text-red-300 text-slate-300 border border-slate-700 transition-colors"
                    >
                      <Ban className="w-3.5 h-3.5" />
                      <span>Ngừng dùng</span>
                    </button>
                  )}

                  {/* Activate button */}
                  {!isActive && (
                    <button
                      type="button"
                      aria-label={`Kích hoạt ${track.id}`}
                      disabled={!hasValidNote}
                      onClick={() =>
                        hasValidNote && handleApproveMusic(track.id, currentNote)
                      }
                      title={
                        !hasValidNote
                          ? "Không thể kích hoạt nhạc nếu thiếu bằng chứng/ghi chú bản quyền"
                          : "Kích hoạt bản nhạc này vào kho dựng video"
                      }
                      className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                        !hasValidNote
                          ? "bg-slate-800 text-slate-500 cursor-not-allowed border border-slate-700/60"
                          : "bg-orange-600 hover:bg-orange-500 text-white shadow-sm cursor-pointer"
                      }`}
                    >
                      Kích hoạt {track.id}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <LessonsSection />

      <details
        data-advanced=""
        data-testid="settings-advanced"
        className="p-5 rounded-2xl bg-slate-900 border border-slate-800 space-y-6"
      >
        <summary className="cursor-pointer text-base font-bold text-white">Nâng cao</summary>
        <p className="text-xs text-slate-400">Dành cho người quản lý máy chủ.</p>
      {settings && (
        <SystemSettingsSection settings={settings} onSaved={(saved) => setSettings(saved)} />
      )}

        <section aria-label="Nhật ký xử lý" className="space-y-2">
          <h2 className="text-base font-bold text-white">Nhật ký xử lý</h2>
          <p className="text-xs text-slate-400">Mọi việc máy đang và đã xử lý, kèm lỗi chi tiết.</p>
          <Link href="/jobs" className="inline-block px-3.5 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold">
            Mở nhật ký xử lý
          </Link>
        </section>
      </details>
    </div>
  );
}
