"use client";

/**
 * "Khói nóng" của MỘT cảnh có nồi đậy vung (R1e-web): hỏi "Vung mở ở giây nào?" trên thanh tua của cảnh.
 *
 * - Thanh tua chạy trong phạm vi cảnh (0 tới độ dài cảnh). "Đặt mốc tại đây" ghi giờ đang chọn thành mốc mở vung,
 *   mốc hiện thành vạch trên thanh; bấm lại để đổi, "Xoá mốc" để bỏ.
 * - Cảnh cần mốc mà chưa có: nút bật khói bị khoá, kèm lời giải thích. Có mốc rồi thì bật được.
 * - Có `videoUrl` (bản dựng thử) thì hiện khung hình ở giờ đang chọn để tìm đúng lúc mở vung.
 * - Component không biết gì về mạng: nơi gọi (SteamLidSection) truyền dữ liệu và các hàm lưu.
 */
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { STEAM_LABEL } from "@/lib/labels";
import HelpButton from "../HelpButton";
import { MARK_STEP_MS, clampMarkMs, markTooLate, ratioInClip } from "./steamModel";
import {
  BAR_ARIA,
  BUSY_TEXT,
  CHANGE_MARK_LABEL,
  CLEAR_MARK_LABEL,
  LATE_MARK_TEXT,
  LOCK_TEXT,
  MARK_TICK_ARIA,
  STEAM_HELP_ARIA,
  STEAM_HELP_TEXT,
  STEAM_OFF_LABEL,
  STEAM_ON_LABEL,
  STEAM_QUESTION,
  STEAM_QUESTION_HINT,
  STEAM_SECTION_ARIA,
  SET_MARK_LABEL,
  markText,
  positionText,
} from "./steamText";

export interface SteamLidPanelProps {
  /** Độ dài cảnh (ms). */
  durationMs: number;
  steam: boolean;
  /** Mốc mở vung đã lưu (ms từ đầu cảnh); null: chưa có. */
  openMs: number | null;
  /** Máy chủ báo: cảnh có nồi đậy vung và chưa có mốc. */
  needsLid: boolean;
  /** Đang lưu (khoá mọi nút). */
  busy?: boolean;
  /** Video đã được duyệt: chỉ xem. */
  readOnly?: boolean;
  /** Lời báo lỗi tiếng Việt từ lần lưu trước. */
  error?: string | null;
  /** Bản dựng thử (`review_url`) và giờ cảnh bắt đầu trong bản đó (ms): để xem khung hình đang chọn. */
  videoUrl?: string | null;
  videoStartMs?: number;
  onToggleSteam: (on: boolean) => void;
  onSetMark: (ms: number) => void;
  onClearMark: () => void;
}

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";
const BUTTON = `min-h-9 whitespace-nowrap rounded-[10px] border px-3.5 text-[13px] font-semibold disabled:opacity-[0.48] ${FOCUS}`;
const LOCK_ID = "steam-lock-reason";

export default function SteamLidPanel({
  durationMs,
  steam,
  openMs,
  needsLid,
  busy = false,
  readOnly = false,
  error = null,
  videoUrl = null,
  videoStartMs = 0,
  onToggleSteam,
  onSetMark,
  onClearMark,
}: SteamLidPanelProps) {
  const [at, setAt] = useState<number>(() => (openMs === null ? 0 : clampMarkMs(openMs, durationMs)));
  const video = useRef<HTMLVideoElement>(null);
  const steps = Math.max(1, Math.ceil(durationMs / MARK_STEP_MS));
  const atMs = clampMarkMs(at, durationMs);

  useEffect(() => {
    const element = video.current;
    if (element) element.currentTime = (videoStartMs + atMs) / 1000;
  }, [atMs, videoStartMs, videoUrl]);

  const hasMark = openMs !== null;
  const locked = !steam && needsLid && !hasMark;
  const frozen = busy || readOnly;
  // Phần đã chọn của thanh: tính tới tâm đầu kéo (14px) để khớp rãnh.
  const filled = { "--ed-p": `calc(7px + (100% - 14px) * ${ratioInClip(atMs, durationMs)})` } as CSSProperties;

  return (
    <section aria-label={STEAM_SECTION_ARIA} className="flex flex-col gap-2.5 rounded-xl border border-ed-line2 bg-ed-panel p-3 text-ed-text">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="m-0 min-w-0 flex-1 text-sm font-semibold">{STEAM_LABEL}</h3>
        <HelpButton label={STEAM_HELP_ARIA}>{STEAM_HELP_TEXT}</HelpButton>
        <button
          type="button"
          aria-pressed={steam}
          aria-describedby={locked ? LOCK_ID : undefined}
          disabled={locked || frozen}
          onClick={() => onToggleSteam(!steam)}
          className={`inline-flex min-h-9 items-center gap-2 whitespace-nowrap rounded-full border px-3 text-xs font-semibold disabled:opacity-[0.48] ${FOCUS} ${
            steam ? "border-ed-free bg-ed-sel text-ed-text" : "border-ed-line2 bg-transparent font-medium text-ed-muted"
          }`}
        >
          <span aria-hidden="true" className={`inline-block h-2 w-2 flex-none rounded-full ${steam ? "bg-ed-free" : "bg-ed-faint"}`} />
          {steam ? STEAM_ON_LABEL : STEAM_OFF_LABEL}
        </button>
      </div>

      {locked ? (
        <p id={LOCK_ID} role="note" className="m-0 rounded-[10px] border border-ed-warn/45 bg-ed-warn/10 px-3 py-2 text-xs text-ed-warn">
          {LOCK_TEXT}
        </p>
      ) : null}

      <div>
        <p className="m-0 text-[13px] font-semibold">{STEAM_QUESTION}</p>
        <p className="m-0 mt-0.5 text-xs text-ed-muted">{STEAM_QUESTION_HINT}</p>
      </div>

      {videoUrl ? (
        <video
          ref={video}
          data-testid="steam-video"
          src={videoUrl}
          muted
          preload="metadata"
          playsInline
          className="mx-auto aspect-[9/16] max-h-[34vh] w-full max-w-[200px] rounded-[10px] border border-ed-line bg-black"
        />
      ) : null}

      <div className="relative">
        <input
          type="range"
          aria-label={BAR_ARIA}
          min={0}
          max={steps}
          value={Math.min(steps, Math.round(atMs / MARK_STEP_MS))}
          disabled={frozen}
          onChange={(event) => setAt(Number(event.target.value) * MARK_STEP_MS)}
          style={filled}
          className="ed-scrub"
        />
        {/* Khung thụt 7px hai bên (nửa đầu kéo): % của vạch khớp đúng vị trí trên rãnh. */}
        {hasMark ? (
          <div className="pointer-events-none absolute inset-y-0 left-[7px] right-[7px]">
            <span
              role="img"
              aria-label={MARK_TICK_ARIA}
              data-testid="steam-mark-tick"
              className="absolute top-1/2 h-4 w-[3px] -translate-x-1/2 -translate-y-1/2 rounded-sm bg-ed-warn"
              style={{ left: `${ratioInClip(openMs, durationMs) * 100}%` }}
            />
          </div>
        ) : null}
      </div>

      <div className="flex flex-nowrap items-center gap-2">
        <span data-testid="steam-position" className="mr-auto min-w-0 text-xs tabular-nums text-ed-muted">
          {positionText(atMs)}
        </span>
        {hasMark ? (
          <button type="button" disabled={frozen} onClick={onClearMark} className={`min-h-9 whitespace-nowrap border-0 bg-transparent px-1 text-xs text-ed-muted underline underline-offset-2 hover:text-ed-text disabled:opacity-[0.48] ${FOCUS}`}>
            {CLEAR_MARK_LABEL}
          </button>
        ) : null}
        <button
          type="button"
          disabled={frozen}
          onClick={() => onSetMark(atMs)}
          className={`${BUTTON} ${hasMark ? "border-ed-line2 bg-ed-sub text-ed-text hover:brightness-125" : "border-ed-primary bg-ed-primary text-white hover:brightness-110"}`}
        >
          {hasMark ? CHANGE_MARK_LABEL : SET_MARK_LABEL}
        </button>
      </div>

      {hasMark ? (
        <p data-testid="steam-mark-text" className="m-0 text-xs font-medium text-ed-free">
          {markText(openMs)}
        </p>
      ) : null}
      {hasMark && markTooLate(openMs, durationMs) ? <p className="m-0 text-xs text-ed-warn">{LATE_MARK_TEXT}</p> : null}
      {busy ? <p className="m-0 text-xs text-ed-muted">{BUSY_TEXT}</p> : null}
      {error ? (
        <p role="alert" className="m-0 text-xs text-ed-bad">
          {error}
        </p>
      ) : null}
    </section>
  );
}
