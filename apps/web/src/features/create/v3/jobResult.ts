import type { JobOut } from "@/lib/api";
import { resultTimelineId } from "@/lib/jobs";

/**
 * Việc đang chờ ở cột phải: Viết luôn / duyệt xong (write), lên ý tưởng (ideas), chỉnh ý tưởng có bảng (revise),
 * chỉnh ý tưởng chưa có bảng (reviseIdea: AI sửa chính ý tưởng đó, không tạo ý mới), lập bảng phân cảnh (board).
 */
export type WatchMode = "write" | "ideas" | "revise" | "reviseIdea" | "board";

export interface JobOutcome {
  /** Kịch bản đã viết xong (đường "Viết luôn" đủ cảnh). */
  timelineId: string | null;
  /** Ý tưởng mà việc này đã lập hoặc đang xét (bảng phân cảnh, hoặc nơi kiểm kho báo thiếu). */
  conceptId: string | null;
}

const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value : null);

/**
 * `JobOut.result` là đối tượng không có kiểu ("Thiếu ở API"): đọc qua hàm này. Máy chủ ghi mã ý tưởng ở
 * `storyboard_concept_id` (lập bảng), `idea_concept_id` (ý chủ tự gõ), `concept_id` (kịch bản) hoặc
 * danh sách `concept_ids`.
 */
export function jobOutcome(job: Pick<JobOut, "result">): JobOutcome {
  const result = job.result ?? {};
  const list = Array.isArray(result["concept_ids"]) ? (result["concept_ids"] as unknown[]) : [];
  return {
    timelineId: resultTimelineId(job),
    conceptId:
      text(result["storyboard_concept_id"]) ??
      text(result["idea_concept_id"]) ??
      text(result["concept_id"]) ??
      text(list[0]) ??
      null,
  };
}
