import type { ReviewDetail } from "@/lib/api";
import { findBannedWords, formatClock, TECHNICAL_CODE } from "@/lib/labels";

const FORMAT = "Định dạng tệp video chưa chuẩn";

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
  black_edge: "Có lúc một mảng đen lớn che mép hình: hãy xem lại đoạn đó.",
  silence_gap: "Có khoảng lặng tiếng dài",
  loudness: "Âm lượng chưa chuẩn",
  tts_cut_off: "Lời đọc bị cắt giữa chừng",
  tts_too_long: "Lời đọc dài hơn video",
  unplayable: "Tệp video không phát được",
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
  end_card_place_card: "Không thêm thẻ kết thúc vì cảnh cuối đã là thẻ địa chỉ quán.",
  end_card_invite_dropped: "Thẻ kết thúc không có lời mời vì câu mời quá dài cho thẻ.",
  panel_label_dropped: "Một nhãn tên món trong đoạn nhiều ô được bỏ để không đè chữ.",
  highlight_plain: "Chữ cần tô nổi không có trong câu nên được để như chữ thường.",
  text_animation_simplified: "Một dòng chữ không dựng được kiểu hiện đã chọn nên được dùng kiểu hiện dần.",
  text_look_skipped: "Một dòng chữ chưa vẽ được kiểu chữ đã chọn nên được để kiểu chữ thường.",
  look_cost_capped:
    "Một dòng chữ dùng kiểu chữ tốn nhiều thời gian dựng nên chỉ hiện dần: mỗi video giữ một kiểu như vậy.",
  label_look_skipped: "Một nhãn không được vẽ vì clip đó chưa có món đã xác minh trên thực đơn.",
  effect_rotation_ignored:
    "Thẻ tên món và danh sách món luôn được vẽ thẳng nên góc xoay đã chọn cho chúng không được dùng.",
  // Giai đoạn B (U12): cảnh báo của máy dựng và bộ kiểm khung hình.
  text_over_source_text: "Chữ đang đè lên chữ có sẵn trong clip gốc: hãy dời sang chỗ trống.",
  plan_deviation: "Kịch bản khác bảng phân cảnh đã duyệt ở vài chỗ mà chưa ghi lý do. Hãy xem lại trước khi dựng.",
  look_label_unverified: "Một nhãn kiểu chữ nói về món nhưng clip bên dưới chưa có món đã xác minh trên thực đơn.",
  text_overlap: "Hai dòng chữ chồng lên nhau mà chưa tìm được chỗ trống: hãy dời hoặc rút ngắn một dòng.",
  steam_needs_lid_time: "Khói nóng cần biết vung nồi mở ở giây nào: hãy đặt mốc mở vung cho cảnh này.",
};

export const AI_CHECK_GENERIC = "AI ghi nhận một điểm cần xem lại";

export interface AiCheckItem {
  text: string;
  serious: boolean;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const baseText = (code: unknown): string => (typeof code === "string" && AI_CHECK_TEXT[code]) || AI_CHECK_GENERIC;

function toItem(code: unknown, severity: unknown, atMs: unknown): AiCheckItem {
  const base = baseText(code);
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

/** Một điểm AI kiểm có mốc giờ: để vẽ chấm lên thanh tua của video (màn "Xem & góp ý"). */
export interface AiCheckPoint {
  /** Câu tiếng Việt, không kèm giờ (giờ do nơi hiển thị ghi). */
  text: string;
  serious: boolean;
  atMs: number;
}

/** Chỉ các phát hiện CÓ `at_ms` (kỹ thuật + biên tập), xếp theo giờ, bỏ trùng mã và giờ. Cảnh báo dựng không có giờ nên không vào đây. */
export function aiCheckPoints(detail: Pick<ReviewDetail, "technical" | "editorial">): AiCheckPoint[] {
  const findings: unknown[] = [];
  for (const stage of ["preview", "review"]) {
    const report = isRecord(detail.technical) ? detail.technical[stage] : null;
    if (isRecord(report) && Array.isArray(report.findings)) findings.push(...report.findings);
  }
  const result = editorialResult(detail);
  if (result && Array.isArray(result.issues)) findings.push(...result.issues);
  const seen = new Set<string>();
  const points: AiCheckPoint[] = [];
  for (const finding of findings) {
    if (!isRecord(finding) || typeof finding.at_ms !== "number" || !(finding.at_ms >= 0)) continue;
    const key = `${String(finding.code)}@${finding.at_ms}`;
    if (seen.has(key)) continue;
    seen.add(key);
    points.push({ text: baseText(finding.code), serious: finding.severity === "error", atMs: finding.at_ms });
  }
  return points.sort((a, b) => a.atMs - b.atMs);
}

export function aiCheckSummary(detail: Pick<ReviewDetail, "editorial">): string | null {
  const result = editorialResult(detail);
  const summary = result && typeof result.summary === "string" ? result.summary.trim() : "";
  return summary && findBannedWords(summary).length === 0 && !TECHNICAL_CODE.test(summary) ? summary : null;
}
