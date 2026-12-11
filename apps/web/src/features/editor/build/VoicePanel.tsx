"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import type { VoiceOut } from "@/lib/api";
import type { AudioPlan } from "./buildModel";
import {
  VOICE_HINT,
  VOICE_LIST_ARIA,
  VOICE_NONE,
  VOICE_NONE_NOTE,
  VOICE_NO_STUDIO,
  VOICE_PICK_NOTE,
  VOICE_PLAYING_LABEL,
  VOICE_SAMPLE_FAILED,
  VOICE_SAMPLE_LABEL,
  VOICE_TITLE,
  VOICE_USED_TAG,
  voiceSampleAria,
} from "./buildText";
import { BTN_SMALL, FOCUS, H2, MUTED, PANEL } from "./buildStyle";

export interface VoicePanelProps {
  plan: AudioPlan;
  /** Giọng đang bật của studio có file mẫu để nghe (`GET /voices/samples`). */
  voices: readonly VoiceOut[];
  /** Giọng mà video này dùng, khi biết chắc. */
  used: VoiceOut | null;
  /** Chỗ tải file ghi âm của chủ (giọng "manual"). */
  recording?: ReactNode;
}

/**
 * Cột trái, khối dưới. Danh sách giọng lấy từ studio. Video không có lời đọc thì ẩn cả khối chọn giọng và nói rõ điều đó.
 * Máy chủ chưa có đường đổi giọng riêng cho từng video nên màn này cho nghe thử và chỉ ra giọng đang dùng, không giả vờ cho chọn.
 */
export default function VoicePanel({ plan, voices, used, recording }: VoicePanelProps) {
  const [playing, setPlaying] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);

  useEffect(
    () => () => {
      audio.current?.pause();
      audio.current = null;
    },
    []
  );

  if (!plan.voiceover) {
    return (
      <section aria-label={VOICE_TITLE} className={PANEL}>
        <h2 className={H2}>{VOICE_TITLE}</h2>
        <p className="m-0 text-[13px] font-medium text-ed-text">{VOICE_NONE}</p>
        <p className={`m-0 ${MUTED}`}>{VOICE_NONE_NOTE}</p>
      </section>
    );
  }

  const listen = (voice: VoiceOut) => {
    audio.current?.pause();
    if (playing === voice.id || !voice.sample_url) {
      setPlaying(null);
      return;
    }
    setFailed(false);
    const next = new Audio(voice.sample_url);
    audio.current = next;
    next.onended = () => setPlaying((now) => (now === voice.id ? null : now));
    next.onerror = () => {
      setPlaying(null);
      setFailed(true);
    };
    setPlaying(voice.id);
    void Promise.resolve(next.play()).catch(() => {
      setPlaying(null);
      setFailed(true);
    });
  };

  return (
    <section aria-label={VOICE_TITLE} className={`${PANEL} min-h-0 overflow-y-auto`}>
      <h2 className={H2}>{VOICE_TITLE}</h2>
      {voices.length === 0 ? (
        <p className={`m-0 ${MUTED}`}>{VOICE_NO_STUDIO}</p>
      ) : (
        <>
          <p className={`m-0 ${MUTED}`}>{VOICE_HINT}</p>
          <ul aria-label={VOICE_LIST_ARIA} className="m-0 flex list-none flex-col gap-1.5 p-0">
            {voices.map((voice) => {
              const isUsed = used?.id === voice.id;
              const isPlaying = playing === voice.id;
              return (
                <li
                  key={voice.id}
                  data-testid="voice-item"
                  data-used={isUsed ? "true" : "false"}
                  className={`flex items-center gap-2.5 rounded-[10px] border px-2.5 py-2 ${isUsed ? "border-ed-accent bg-ed-sel" : "border-ed-line bg-ed-sub"}`}
                >
                  <span aria-hidden="true" className={`inline-block h-2 w-2 flex-none rounded-full ${isUsed ? "bg-ed-accent" : "bg-ed-faint"}`} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[13px] font-semibold text-ed-text">{voice.display_name}</div>
                    {isUsed ? <div className="text-xs text-ed-accent">{VOICE_USED_TAG}</div> : null}
                  </div>
                  {voice.sample_url ? (
                    <button
                      type="button"
                      aria-label={voiceSampleAria(voice.display_name)}
                      aria-pressed={isPlaying}
                      onClick={() => listen(voice)}
                      className={`${BTN_SMALL} ${isPlaying ? "border-ed-free text-ed-free" : "text-ed-accent"} ${FOCUS}`}
                    >
                      {isPlaying ? VOICE_PLAYING_LABEL : `▶ ${VOICE_SAMPLE_LABEL}`}
                    </button>
                  ) : null}
                </li>
              );
            })}
          </ul>
          {failed ? (
            <p role="alert" className="m-0 text-xs text-ed-bad">
              {VOICE_SAMPLE_FAILED}
            </p>
          ) : null}
          {used ? null : <p className={`m-0 ${MUTED}`}>{VOICE_PICK_NOTE}</p>}
        </>
      )}
      {recording}
    </section>
  );
}
