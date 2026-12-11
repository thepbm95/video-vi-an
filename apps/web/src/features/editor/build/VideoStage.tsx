"use client";

import { useRef, useState, type ReactNode } from "react";
import { clockOf, sceneNumberAt } from "./buildModel";
import { PAUSE_ARIA, PLAY_ARIA, SOUND_ARIA, SOUND_OFF, SOUND_ON, playTime, scrubAria, stageBadge } from "./buildText";
import { BTN_SMALL, FOCUS } from "./buildStyle";

/** Khung dọc 9:16 của bản xem thử: chứa video hoặc lời báo trạng thái dựng. */
export function StageFrame({ children, badge }: { children: ReactNode; badge?: string }) {
  return (
    <div className="flex min-h-0 w-full flex-1 items-center justify-center">
      <div className="relative flex aspect-[9/16] h-full max-w-full select-none items-center justify-center overflow-hidden rounded-[14px] border border-ed-line2 bg-[#0F0C0A] shadow-[0_14px_40px_rgba(0,0,0,0.5)]">
        {children}
        {badge ? (
          <span className="absolute left-2.5 top-2.5 rounded-lg border border-ed-line2 bg-ed-bg/80 px-2 py-1 text-xs font-semibold text-ed-accent">{badge}</span>
        ) : null}
      </div>
    </div>
  );
}

export interface VideoStageProps {
  /** Bản đang xem là bản đã duyệt: khung xem ghi "Bản đã duyệt" thay "Bản dựng thử". */
  approved?: boolean;
  src: string;
  /** Thời lượng đang hiện (một nguồn, do màn cha giữ): độ dài thật của video nếu đã biết, không thì của kịch bản. */
  durationMs: number;
  /** Video báo độ dài thật (ms). */
  onDuration?: (ms: number) => void;
  clips: readonly { index: number; timeline_in_ms: number; duration_ms: number }[];
  /** Bản dựng có lời đọc hoặc giữ tiếng gốc: có thì mới hiện nút tiếng. */
  sound: boolean;
}

/** Video bản xem thử và thanh phát (phát/dừng, tua, bật tắt tiếng). */
export default function VideoStage({ src, durationMs, onDuration, clips, sound, approved = false }: VideoStageProps) {
  const video = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [now, setNow] = useState(0);
  const [muted, setMuted] = useState(false);

  const toggle = () => {
    const element = video.current;
    if (!element) return;
    if (element.paused) void Promise.resolve(element.play()).catch(() => setPlaying(false));
    else element.pause();
  };
  const seek = (value: number) => {
    const at = value / 10;
    if (video.current) video.current.currentTime = at;
    setNow(at);
  };

  return (
    <>
      <StageFrame badge={stageBadge(clockOf(durationMs), approved)}>
        <video
          ref={video}
          data-testid="review-video-player"
          src={src}
          playsInline
          muted={muted}
          onClick={toggle}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onEnded={() => setPlaying(false)}
          onTimeUpdate={(event) => setNow(event.currentTarget.currentTime)}
          onLoadedMetadata={(event) => {
            if (Number.isFinite(event.currentTarget.duration) && event.currentTarget.duration > 0) onDuration?.(Math.round(event.currentTarget.duration * 1000));
          }}
          className="h-full w-full bg-black object-cover"
        />
      </StageFrame>
      <div className="flex w-full max-w-[500px] flex-none items-center gap-2.5 rounded-xl border border-ed-line bg-ed-panel px-3 py-1.5">
        <button
          type="button"
          aria-label={playing ? PAUSE_ARIA : PLAY_ARIA}
          onClick={toggle}
          className={`inline-flex h-9 w-9 flex-none items-center justify-center rounded-full border-0 bg-ed-text text-ed-bg ${FOCUS}`}
        >
          <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="currentColor">
            {playing ? <path d="M6 4h4v16H6zM14 4h4v16h-4z" /> : <path d="M7 4l13 8-13 8z" />}
          </svg>
        </button>
        <span className="whitespace-nowrap text-xs tabular-nums text-ed-muted">{playTime(clockOf(now * 1000), clockOf(durationMs), sceneNumberAt(clips, now * 1000))}</span>
        <input
          type="range"
          aria-label={scrubAria(approved)}
          min={0}
          max={Math.max(1, Math.round(durationMs / 100))}
          value={Math.min(Math.round(now * 10), Math.max(1, Math.round(durationMs / 100)))}
          onChange={(event) => seek(Number(event.target.value))}
          className={`h-6 flex-1 cursor-pointer accent-ed-accent ${FOCUS}`}
        />
        {sound ? (
          <button type="button" aria-label={SOUND_ARIA} aria-pressed={!muted} onClick={() => setMuted((value) => !value)} className={BTN_SMALL}>
            {muted ? SOUND_OFF : SOUND_ON}
          </button>
        ) : null}
      </div>
    </>
  );
}
