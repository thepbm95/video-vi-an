/**
 * Dữ liệu "AI báo" của màn Biên tập (task U13): đọc kết quả AI kiểm của bản dựng gần nhất (`GET /reviews/{id}`) thành thứ
 * màn Biên tập dùng. Thuần: không React, không mạng.
 */
import { aiCheckItems, aiCheckPoints, aiCheckSummary, type AiCheckItem, type AiCheckPoint } from "@/features/create/aiCheck";
import type { ReviewDetail, TimelineDetail } from "@/lib/api";
import { friendlyText } from "@/lib/labels";
import { clipIndexAtMs } from "../editorModel";
import { clipsWithSourceText } from "../sourceText";

export interface ReviewInfo {
  /** Đã có bản dựng. */
  hasRender: boolean;
  /** Video để xem và góp ý: bản dựng thử, hoặc bản duyệt (`review_url`); null khi chưa có. */
  videoUrl: string | null;
  points: AiCheckPoint[];
  items: AiCheckItem[];
  summary: string | null;
  /** Lý do bản dựng hỏng (câu tiếng Việt), hoặc null. */
  failure: string | null;
}

export const NO_REVIEW: ReviewInfo = { hasRender: false, videoUrl: null, points: [], items: [], summary: null, failure: null };

const FAILED_FALLBACK = "Máy chưa dựng được video này.";
const VIETNAMESE = /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i;

/** Lý do hỏng: chỉ giữ câu tiếng Việt đã qua lọc; câu thô của máy (không có dấu tiếng Việt) thì dùng câu thay thế. */
function failureText(raw: string | null | undefined): string {
  const text = friendlyText(raw, FAILED_FALLBACK).text;
  return VIETNAMESE.test(text) ? text : FAILED_FALLBACK;
}

/** Từ chi tiết bản dựng của máy chủ; `null` (chưa dựng hoặc không đọc được) là chưa có gì. */
export function reviewInfoOf(detail: ReviewDetail | null | undefined): ReviewInfo {
  if (!detail) return NO_REVIEW;
  return {
    hasRender: true,
    videoUrl: detail.review_url || detail.preview_url || null,
    points: aiCheckPoints(detail),
    items: aiCheckItems(detail),
    summary: aiCheckSummary(detail),
    failure: detail.status === "failed" ? failureText(detail.last_error) : null,
  };
}

/**
 * Bản dựng đã có để xem (bước 3 của hướng dẫn): có bản dựng và lần dựng đó không lỗi. Bản dựng mới nhất lỗi
 * thì chưa có gì để dựng-thử-và-chốt, nên hướng dẫn không nhảy sang bước 3.
 */
export function hasViewableBuild(review: Pick<ReviewInfo, "hasRender" | "failure">): boolean {
  return review.hasRender && review.failure === null;
}

/**
 * Cảnh "AI báo" (chỉ số cảnh, tăng dần): cảnh có chữ sẵn trong clip gốc, và cảnh đang phát ở giờ của mỗi chỗ AI ghi
 * nhận có mốc giờ. Mốc giờ tính theo video đã dựng, nên chỉ dùng được khi video không bị sửa dài ngắn kể từ bản dựng đó:
 * nơi gọi chỉ truyền `points` khi cảnh của kịch bản khớp bản dựng.
 */
export function flaggedScenes(detail: Pick<TimelineDetail, "lineage">, points: readonly AiCheckPoint[] = []): number[] {
  const flagged = new Set(clipsWithSourceText(detail));
  const clips = detail.lineage.clips.map((clip) => ({ timelineInMs: clip.timeline_in_ms, durationMs: clip.duration_ms }));
  if (clips.length > 0) for (const point of points) flagged.add(detail.lineage.clips[clipIndexAtMs(clips, point.atMs)].index);
  return [...flagged].sort((a, b) => a - b);
}
