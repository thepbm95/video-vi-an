"use client";

/**
 * Nối "Khói nóng" của cảnh đang chọn với máy chủ (R1e-web): hỏi `overlay-layout` cảnh nào có nồi cần mốc mở vung,
 * rồi lưu mốc (`PATCH .../overlays`) và bật / tắt khói (`PATCH .../edit`, set_effects). Chỉ hiện khi cảnh cần mốc hoặc đã có mốc;
 * cảnh khác, hoặc máy chủ không trả lời: không hiện gì (như trước).
 */
import { useCallback, useEffect, useState } from "react";
import type { TimelineDetail } from "@/lib/api";
import SteamLidPanel from "./SteamLidPanel";
import { getSteamClips, setSteamOn, setSteamOpen } from "./steamApi";
import { showSteamSection, steamClipAt, type SteamClipFlags } from "./steamModel";
import { NO_VERSION_TEXT, OUT_OF_RANGE_TEXT, CLEAR_BLOCKED_TEXT, SET_FAILED_TEXT, TOGGLE_FAILED_TEXT } from "./steamText";

export interface SteamLidSectionProps {
  /** Bản kịch bản đang xem (đổi sau mỗi lần lưu). */
  timeline: Pick<TimelineDetail, "id" | "updated_at">;
  /** Chỉ số, độ dài và giờ bắt đầu (trong bản dựng thử) của cảnh đang chọn. */
  clipIndex: number;
  durationMs: number;
  startMs: number;
  videoUrl?: string | null;
  readOnly?: boolean;
  /** Máy chủ trả bản kịch bản mới sau khi lưu. */
  onTimeline: (detail: TimelineDetail) => void;
  /** Báo một thay đổi hiệu ứng đã áp ngay (cho bộ đếm góp ý). */
  onEffectEdit?: (key: string) => void;
}

const codeOf = (err: unknown): string | undefined => (typeof err === "object" && err !== null ? (err as { code?: string }).code : undefined);

function saveFailedText(err: unknown, fallback: string): string {
  const code = codeOf(err);
  if (code === "steam_open_out_of_range") return OUT_OF_RANGE_TEXT;
  if (code === "steam_needs_lid_time") return CLEAR_BLOCKED_TEXT;
  return fallback;
}

export default function SteamLidSection({ timeline, clipIndex, durationMs, startMs, videoUrl = null, readOnly = false, onTimeline, onEffectEdit }: SteamLidSectionProps) {
  const [clips, setClips] = useState<SteamClipFlags[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { id, updated_at: updatedAt } = timeline;

  useEffect(() => setError(null), [clipIndex]);

  // Cờ của máy chủ lấy lại sau mỗi lần lưu (đổi `updated_at`). Máy chủ không trả lời: giữ như cũ, không hiện gì thêm.
  useEffect(() => {
    let alive = true;
    getSteamClips(id).then(
      (list) => {
        if (alive) setClips(list);
      },
      () => undefined
    );
    return () => {
      alive = false;
    };
  }, [id, updatedAt]);

  const patchClip = useCallback(
    (change: Partial<SteamClipFlags>) =>
      setClips((list) => list.map((clip) => (clip.clip_index === clipIndex ? { ...clip, ...change } : clip))),
    [clipIndex]
  );

  const save = async (work: () => Promise<TimelineDetail>, onDone: () => void, fallback: string) => {
    setBusy(true);
    setError(null);
    try {
      const detail = await work();
      onDone();
      onEffectEdit?.(`steam:${clipIndex}`);
      onTimeline(detail);
    } catch (err) {
      setError(saveFailedText(err, fallback));
    } finally {
      setBusy(false);
    }
  };

  const clip = steamClipAt(clips, clipIndex);
  if (!showSteamSection(clip) || clip === null) return null;

  const mark = (ms: number | null) => {
    if (updatedAt == null) {
      setError(NO_VERSION_TEXT);
      return;
    }
    void save(
      async () => (await setSteamOpen(id, updatedAt, clipIndex, ms)).timeline,
      // Xoá mốc thì cảnh lại cần mốc; máy chủ nói lại chính xác ở lần lấy cờ kế tiếp.
      () => patchClip(ms === null ? { steam_open_ms: null, steam_needs_lid_time: true } : { steam_open_ms: ms, steam_needs_lid_time: false }),
      SET_FAILED_TEXT
    );
  };

  return (
    <SteamLidPanel
      key={clipIndex}
      durationMs={durationMs}
      steam={clip.steam}
      openMs={clip.steam_open_ms}
      needsLid={clip.steam_needs_lid_time}
      busy={busy}
      readOnly={readOnly}
      error={error}
      videoUrl={videoUrl}
      videoStartMs={startMs}
      onToggleSteam={(on) =>
        void save(async () => (await setSteamOn(id, clipIndex, on)).timeline, () => patchClip({ steam: on }), TOGGLE_FAILED_TEXT)
      }
      onSetMark={(ms) => mark(ms)}
      onClearMark={() => mark(null)}
    />
  );
}
