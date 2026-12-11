/**
 * Mô hình thuần của màn con "Dựng & duyệt" mới (task U-render): món cần xác nhận, giọng đọc, lý do sửa, khoá nút.
 * Không React, không mạng.
 */
import type { ClaimView, RenderStatus, VoiceOut } from "@/lib/api";
import { IN_FLIGHT_STATUSES } from "@/lib/labels";
import {
  BLOCK_IDEA,
  BLOCK_MENU_MISSING,
  BLOCK_UPLOADING,
  REASON_COVER,
  REASON_SCENE,
  REASON_SPELLING,
  REASON_TEXT_HARD,
  REASON_TOO_FAST,
  REASON_VOICE,
  blockDishes,
} from "./buildText";

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);

/* ---------- Món cần xác nhận ---------- */

export type DishState = "confirmed" | "needs_tick" | "unknown";

export interface DishItem {
  /** Số thứ tự của câu trong kịch bản (đi tới máy chủ khi tick hoặc sửa). */
  index: number;
  /** Câu mang tên món (kind "dish_name"); khác thì là câu khác đang chờ người xác nhận. */
  isDish: boolean;
  name: string;
  text: string;
  state: DishState;
}

/**
 * Các món nêu trong video: mọi câu nói về món, cộng câu khác đang chờ người xác nhận (chúng chặn dựng nên phải thấy được).
 * "Đã xác nhận" = máy chủ không còn chặn (đã khớp menu hoặc chủ đã tick). Món không có tên là "Chưa rõ món".
 * Luật: món chưa xác nhận không bao giờ hiện tên trên video; màn này chỉ nói rõ điều đó, không mở khoá gì.
 */
export function dishItems(claims: readonly ClaimView[]): DishItem[] {
  return claims
    .filter((claim) => claim.kind === "dish_name" || (claim.blocking && !claim.approved))
    .map((claim) => {
      const isDish = claim.kind === "dish_name";
      const name = (isDish ? (claim.dish_name ?? "") : claim.text).trim();
      const pending = claim.blocking && !claim.approved;
      const state: DishState = isDish && !name ? "unknown" : pending ? "needs_tick" : "confirmed";
      return { index: claim.index, isDish, name, text: claim.text, state };
    });
}

export interface DishCounts {
  total: number;
  clear: number;
  unclear: number;
}

export function dishCounts(items: readonly DishItem[]): DishCounts {
  const clear = items.filter((item) => item.state === "confirmed").length;
  return { total: items.length, clear, unclear: items.length - clear };
}

/* ---------- Giọng đọc ---------- */

export interface AudioPlan {
  voiceover: boolean;
  keepSourceAudio: boolean;
  voiceProfileId: string | null;
}

/** `TimelineDetail.data` không có kiểu trong API: đọc tracks.audio phòng thủ. */
export function readAudioPlan(detail: { data?: unknown }): AudioPlan {
  const tracks = isRecord(detail.data) && isRecord(detail.data.tracks) ? detail.data.tracks : null;
  const audio = tracks && isRecord(tracks.audio) ? tracks.audio : null;
  const voiceover = audio && isRecord(audio.voiceover) ? audio.voiceover : null;
  return {
    voiceover: voiceover?.enabled === true,
    keepSourceAudio: audio?.keep_source_audio === true,
    voiceProfileId: typeof voiceover?.voice_profile_id === "string" && voiceover.voice_profile_id ? voiceover.voice_profile_id : null,
  };
}

/** Lời cảnh báo của máy dựng cho biết lời đọc bị bỏ (tắt, chưa bật giọng, thiếu file ghi âm). */
const VOICE_DROPPED = /^voiceover_(disabled|no_voice|recording_missing)\b/;

/** Bản dựng có lời đọc thật: kế hoạch có lời đọc và máy dựng không báo là đã bỏ nó. */
export function builtWithVoice(plan: AudioPlan, warnings: readonly string[] = []): boolean {
  return plan.voiceover && !warnings.some((line) => VOICE_DROPPED.test(line));
}

/** Nút "Tiếng: Bật" chỉ có nghĩa khi bản dựng có lời đọc hoặc giữ tiếng gốc; video im thì ẩn. */
export function hasSound(plan: AudioPlan, warnings: readonly string[] = []): boolean {
  return builtWithVoice(plan, warnings) || plan.keepSourceAudio;
}

/** Giọng mà video này dùng: giọng ghi trong kế hoạch, hoặc giọng duy nhất đang bật; nhiều giọng mà không ghi thì chưa biết. */
export function voiceInUse(voices: readonly VoiceOut[], plan: AudioPlan): VoiceOut | null {
  const same = (a: string, b: string) => a.replace(/-/g, "").toLowerCase() === b.replace(/-/g, "").toLowerCase();
  if (plan.voiceProfileId) return voices.find((voice) => same(voice.id, plan.voiceProfileId as string)) ?? null;
  return voices.length === 1 ? voices[0] : null;
}

/* ---------- Khoá nút dựng ---------- */

export type MenuState = "unknown" | "ok" | "missing" | "failed";

export function buildBlockers(input: {
  menu: MenuState;
  menuCheckingText: string;
  menuFailedText: string;
  uploading: boolean;
  claims: readonly ClaimView[];
  ideaPending: boolean;
}): string[] {
  const reasons: string[] = [];
  if (input.menu === "missing") reasons.push(BLOCK_MENU_MISSING);
  if (input.menu === "unknown") reasons.push(input.menuCheckingText);
  if (input.menu === "failed") reasons.push(input.menuFailedText);
  if (input.uploading) reasons.push(BLOCK_UPLOADING);
  const unconfirmed = input.claims.filter((claim) => claim.blocking && !claim.approved).length;
  if (unconfirmed > 0) reasons.push(blockDishes(unconfirmed));
  if (input.ideaPending) reasons.push(BLOCK_IDEA);
  return reasons;
}

/** Máy chủ đóng băng câu của kịch bản khi video đang dựng, chờ duyệt hoặc đã duyệt: lúc đó không tick, không sửa tên món được. */
export function claimsFrozen(status: RenderStatus | null | undefined, building: boolean): boolean {
  if (building) return true;
  return Boolean(status && (IN_FLIGHT_STATUSES.includes(status) || status === "awaiting_human_review" || status === "approved"));
}

/* ---------- Yêu cầu sửa ---------- */

/** Chip lý do. "Nhạc át lời đọc" đã bỏ (video xuất ra không có nhạc); chip về giọng đọc chỉ hiện khi video có lời đọc. */
export function reasonChips(voice: boolean): string[] {
  return [REASON_SPELLING, REASON_COVER, REASON_TOO_FAST, REASON_SCENE, ...(voice ? [REASON_VOICE] : []), REASON_TEXT_HARD];
}

/** Gửi yêu cầu sửa bị khoá tới khi có ít nhất một lý do đã chọn hoặc có chữ ghi thêm. */
export function canSendRevision(reasons: readonly string[], note: string): boolean {
  return reasons.length > 0 || note.trim().length > 0;
}

/** Ghi chú gửi cho AI: các lý do đã chọn rồi chữ tự ghi (máy chủ chỉ nhận một đoạn chữ). */
export function revisionNote(reasons: readonly string[], note: string): string {
  const parts: string[] = [];
  if (reasons.length > 0) parts.push(`Lý do: ${reasons.join("; ")}.`);
  if (note.trim()) parts.push(note.trim());
  return parts.join("\n");
}

/* ---------- Thanh phát ---------- */

/** Mốc giờ dạng "0:08" (phút không đệm số 0). */
export function clockOf(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

/**
 * Thời lượng hiện ở khung xem, thanh đáy và thanh phát: MỘT nguồn. Có độ dài thật của video đang xem thì dùng nó,
 * chưa biết thì dùng thời lượng kịch bản.
 */
export function displayDurationMs(videoMs: number | null | undefined, scriptMs: number): number {
  return typeof videoMs === "number" && Number.isFinite(videoMs) && videoMs > 0 ? videoMs : Math.max(0, scriptMs);
}

/**
 * Bản xem được của thanh đáy. "none": chưa có bản nào, hoặc bản dựng mới nhất lỗi; "previous": lần dựng lại vừa lỗi
 * nhưng bản trước (trạng thái cũ của kịch bản) vẫn xem được; "current": bản dựng mới nhất xem được.
 */
export type BuildViewKind = "current" | "previous" | "none";
export function viewableBuild(input: { hasVideoUrl: boolean; status: RenderStatus | null | undefined; jobFailed: boolean }): BuildViewKind {
  if (!input.hasVideoUrl || !input.status || input.status === "failed") return "none";
  if (IN_FLIGHT_STATUSES.includes(input.status)) return "none";
  return input.jobFailed ? "previous" : "current";
}

/** Số cảnh (từ 1) đang phát ở mốc `ms`, hoặc null khi chưa biết cảnh nào. */
export function sceneNumberAt(clips: readonly { index: number; timeline_in_ms: number; duration_ms: number }[], ms: number): number | null {
  if (clips.length === 0) return null;
  const sorted = [...clips].sort((a, b) => a.timeline_in_ms - b.timeline_in_ms);
  let found = sorted[0];
  for (const clip of sorted) if (ms >= clip.timeline_in_ms) found = clip;
  return found.index + 1;
}
