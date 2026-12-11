/**
 * Ba lời gọi API của chân màn Biên tập (task U9): gửi gom góp ý, xem AI đã đổi gì, hỏi việc viết lại.
 * Kiểu lấy từ generated.ts (E2a, E3). Test mock chính module này.
 */
import { ApiError, apiRequest, getJobDetail, type JobOut } from "@/lib/api";
import type { components } from "@/lib/generated";
import { friendlyError, friendlyJobError, friendlyText } from "@/lib/labels";
import type { ReviseBatchIn } from "../editorFixtures.types";
import {
  REVISE_CONFLICT_FALLBACK,
  REVISE_FAILED_FALLBACK,
  REVISE_INVALID_FALLBACK,
  REVISE_NO_QUOTA_TEXT,
} from "./footerText";

export type ReviseBatchWire = components["schemas"]["ReviseBatchIn"];
export type ReviseBatchOut = components["schemas"]["ReviseBatchOut"];
export type TimelineDiff = components["schemas"]["TimelineDiffOut"];

/** Ghi chú cả video dài tối đa 1000 ký tự (giới hạn của bảng góp ý ở máy chủ). */
const WHOLE_NOTE_MAX = 1000;

/**
 * Đổi nội dung `toReviseBatch` (editorModel) sang dạng máy chủ nhận (`ReviseBatchIn`, cấm trường lạ). Tên trường đã khớp
 * (`text_edits[].index`); cảnh chưa xem mà có ghi chú đi với `verdict: null` + `note` (E2a-fix: máy chủ ghi là góp ý cho
 * cảnh, không ghim, không loại), KHÔNG gộp vào ghi chú cả video.
 */
export function toWireBatch(batch: ReviseBatchIn): ReviseBatchWire {
  return {
    scene_reviews: batch.scene_reviews.map((review) => ({
      clip_index: review.clip_index,
      verdict: review.verdict,
      reason_codes: [...review.reason_codes],
      note: review.note,
    })),
    text_edits: batch.text_edits.map((edit) => ({ index: edit.index, text: edit.text })),
    marks: batch.marks.map((mark) => ({ at_ms: mark.at_ms, clip_index: mark.clip_index, text: mark.text })),
    whole_note: batch.whole_note === null ? null : batch.whole_note.slice(0, WHOLE_NOTE_MAX),
  };
}

/**
 * Lô không có gì để gửi: không cảnh nào có quyết định hay ghi chú, không chữ sửa, không ghi chú khi xem, không ghi chú chung.
 * Chuyển cảnh và hiệu ứng đã áp ngay lên kịch bản nên không nằm trong lô; chỉ có chúng thì không gửi (máy chủ trả 422).
 */
export function isBatchEmpty(batch: ReviseBatchIn): boolean {
  return batch.scene_reviews.length === 0 && batch.text_edits.length === 0 && batch.marks.length === 0 && !batch.whole_note;
}

/** `POST /api/timelines/{id}/revise-batch`: xếp MỘT việc viết lại và ghi từng góp ý (202). */
export async function reviseBatch(timelineId: string, batch: ReviseBatchIn): Promise<ReviseBatchOut> {
  return apiRequest<ReviseBatchOut>(`/api/timelines/${encodeURIComponent(timelineId)}/revise-batch`, {
    method: "POST",
    body: JSON.stringify(toWireBatch(batch)),
  });
}

/** `GET /api/timelines/{id}/diff`: AI đã đổi gì so với bản nó sửa hoặc làm lại (câu tiếng Việt do máy chủ viết). */
export async function getTimelineDiff(timelineId: string): Promise<TimelineDiff> {
  return apiRequest<TimelineDiff>(`/api/timelines/${encodeURIComponent(timelineId)}/diff`);
}

export async function getRevisionJob(jobId: string): Promise<JobOut> {
  return getJobDetail(jobId);
}

const VIETNAMESE_LETTER = /[ăâđêôơưàáạảãầấậẩẫằắặẳẵèéẹẻẽềếệểễìíịỉĩòóọỏõồốộổỗờớợởỡùúụủũừứựửữỳýỵỷỹ]/i;

/** Chữ phải là tiếng Việt (có dấu) thì mới hiện; chữ tiếng Anh của mạng hay máy ("Failed to fetch") dùng câu thay thế. */
function onlyVietnamese(text: string, fallback: string): string {
  return VIETNAMESE_LETTER.test(text) ? text : fallback;
}

/** Một câu của máy chủ (do tên người đọc được): qua lọc từ cấm / mã kỹ thuật, rồi phải là tiếng Việt. */
export function readableLine(message: string, fallback: string): string {
  return onlyVietnamese(friendlyText(message, fallback).text, fallback);
}

/** Lý do một việc hỏng, theo `last_error` của việc. */
export function readableJobError(job: Parameters<typeof friendlyJobError>[0], fallback: string): string {
  return onlyVietnamese(friendlyJobError(job, fallback).text, fallback);
}

/** Lỗi gọi API thành câu tiếng Việt; lỗi mạng ("Failed to fetch") thì dùng câu thay thế. */
export function readableError(err: unknown, fallback: string): string {
  return onlyVietnamese(friendlyError(err, fallback).text, fallback);
}

/**
 * Câu báo lỗi khi gửi gom. 402: hết lượt dùng AI. 409 / 422: câu tiếng Việt máy chủ viết (chỉ khi lỗi có mã của máy chủ,
 * tức đã qua lọc của nó; lỗi kiểm dữ liệu của khung thì dùng câu thay thế). Còn lại: câu chung.
 */
export function reviseErrorText(err: unknown): string {
  const status = err instanceof ApiError ? err.status : 0;
  if (status === 402) return REVISE_NO_QUOTA_TEXT;
  if (status !== 409 && status !== 422) return REVISE_FAILED_FALLBACK;
  const fallback = status === 409 ? REVISE_CONFLICT_FALLBACK : REVISE_INVALID_FALLBACK;
  // Chỉ tin câu có mã lỗi của máy chủ; lỗi kiểm dữ liệu của khung (không mã) thường là tiếng Anh.
  return err instanceof ApiError && err.code ? readableError(err, fallback) : fallback;
}
