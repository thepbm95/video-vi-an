import type { ReviewDetail } from "@/lib/api";
import { findBannedWords, formatClock, TECHNICAL_CODE } from "@/lib/labels";

const FORMAT = "Định dạng file video chưa chuẩn";

/** Technical QC codes (qc/technical.py), editorial codes (planning/schemas.py QcCode), warning prefixes. */
export const AI_CHECK_TEXT: Record<string, string> = {
  hook_mismatch: "Chữ mở đầu chưa khớp với hình đầu video",
  unclear_without_sound: "Tắt tiếng thì người xem khó hiểu nội dung",
  unverified_claim: "Có lời giới thiệu chưa được xác nhận",
  unverified_dish: "Có tên món chưa được xác nhận",
  repetitive: "Có cảnh hoặc câu chữ bị lặp",
  over_promotional: "Lời lẽ quảng cáo hơi quá",
  weak_ending: "Đoạn kết chưa đủ hấp dẫn",
  voiceover_redundant: "Lời đọc lặp lại chữ trên hình",
  voiceover_tone: "Giọng lời đọc chưa hợp",
  pacing: "Nhịp chuyển cảnh chưa hợp",
  text_overflow: "Chữ trên hình bị tràn khung",
  audio_clipped: "Âm thanh bị rè, vỡ tiếng",
  audio_silent: "Video không có tiếng",
  audio_missing: "Video thiếu tiếng",
  black_frames: "Có đoạn hình bị đen",
  silence_gap: "Có khoảng lặng tiếng dài",
  loudness: "Âm lượng chưa chuẩn",
  tts_cut_off: "Lời đọc bị cắt giữa chừng",
  tts_too_long: "Lời đọc dài hơn video",
  unplayable: "File video không phát được",
  duration: "Độ dài video chưa đúng",
  video_codec: FORMAT,
  audio_codec: FORMAT,
  container: FORMAT,
  pixel_format: FORMAT,
  rotation: FORMAT,
  format: FORMAT,
  format_name: FORMAT,
  voiceover_disabled: "Video dựng không có lời đọc",
  voiceover_no_voice: "Chưa bật giọng đọc nào nên video không có lời đọc",
  editorial_qc_unavailable: "AI chưa xem lại được nội dung lần này",
  scope_clips_gone: "Một số clip đã chọn không còn dùng được nên không có trong video",
  end_card_skipped: "Chưa có thẻ kết thúc: hãy nhập Thông tin nhà hàng trong Cài đặt, hoặc thông tin quá dài.",
  end_card_map_dropped:
    "Thẻ kết thúc không có bản đồ vì thông tin nhà hàng dài: viết ngắn lại trong Cài đặt nếu muốn hiện bản đồ.",
  end_card_invite_dropped: "Thẻ kết thúc không có lời mời vì câu mời quá dài cho thẻ.",
  panel_label_dropped: "Một nhãn tên món trong đoạn nhiều ô được bỏ để không đè chữ.",
  highlight_plain: "Chữ cần tô nổi không có trong câu nên được để như chữ thường.",
  text_animation_simplified: "Một dòng chữ quá dài cho kiểu đổi màu nên được dùng kiểu hiện dần.",
};

export const AI_CHECK_GENERIC = "AI ghi nhận một điểm cần xem lại";

export interface AiCheckItem {
  text: string;
  serious: boolean;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function toItem(code: unknown, severity: unknown, atMs: unknown): AiCheckItem {
  const base = (typeof code === "string" && AI_CHECK_TEXT[code]) || AI_CHECK_GENERIC;
  const at = typeof atMs === "number" && atMs >= 0 ? ` (lúc ${formatClock(atMs)})` : "";
  return { text: `${base}${at}`, serious: severity === "error" };
}

function fromFindings(list: unknown): AiCheckItem[] {
  return Array.isArray(list) ? list.filter(isRecord).map((f) => toItem(f.code, f.severity, f.at_ms)) : [];
}

function editorialResult(detail: Pick<ReviewDetail, "editorial">): Record<string, unknown> | null {
  return isRecord(detail.editorial) && isRecord(detail.editorial.result) ? detail.editorial.result : null;
}

/** Code of a render warning: the text before ":"; the highlight fallback has no code, only "highlight of overlay N: ...". */
function warningCode(warning: string): string {
  return warning.startsWith("highlight of overlay") ? "highlight_plain" : warning.split(":")[0].trim();
}

export function aiCheckItems(detail: Pick<ReviewDetail, "technical" | "editorial" | "warnings">): AiCheckItem[] {
  const items: AiCheckItem[] = [];
  for (const stage of ["preview", "review"]) {
    const report = isRecord(detail.technical) ? detail.technical[stage] : null;
    if (isRecord(report)) items.push(...fromFindings(report.findings));
  }
  const result = editorialResult(detail);
  if (result) items.push(...fromFindings(result.issues));
  for (const warning of detail.warnings ?? []) items.push(toItem(warningCode(warning), "warning", null));
  const seen = new Set<string>();
  return items.filter((item) => {
    if (seen.has(item.text)) return false;
    seen.add(item.text);
    return true;
  });
}

export function aiCheckSummary(detail: Pick<ReviewDetail, "editorial">): string | null {
  const result = editorialResult(detail);
  const summary = result && typeof result.summary === "string" ? result.summary.trim() : "";
  return summary && findBannedWords(summary).length === 0 && !TECHNICAL_CODE.test(summary) ? summary : null;
}
