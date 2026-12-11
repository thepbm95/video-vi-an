/**
 * Hai lời gọi API của popover chuyển cảnh (task U6, nối `revert_event` ở U9-polish). Kiểu viết tay (cùng tên trường với
 * `generated.ts`; `EventRef` lấy thẳng từ đó). Test mock chính module này.
 */
import { apiRequest, type TimelineDetail } from "@/lib/api";
import type { components } from "@/lib/generated";

/** Một chuyển cảnh kiểu video này được dùng: `strong` do server quyết (luật tối đa N chuyển cảnh mạnh). */
export interface TransitionOption {
  id: string;
  label: string;
  strong: boolean;
}

/** `GET /api/formats/{id}/transitions`. */
export interface FormatTransitions {
  format: string;
  name: string;
  max_strong: number;
  transitions: TransitionOption[];
}

/** Điều server đã tự sửa sau khi áp (câu tiếng Việt cho người đọc). */
export interface EditFix {
  code: string;
  message: string;
  clip_index?: number | null;
  text_index?: number | null;
}

/** Mã một sự kiện góp ý vừa ghi (E1-ids): dùng để hoàn tác bằng `revert_event`. `op_index`: thao tác nào của yêu cầu sinh ra nó. */
export type EventRef = components["schemas"]["EventRef"];

/** `PATCH /api/timelines/{id}/edit` (chỉ phần dùng ở đây: `TimelineEditOut`). */
export interface TimelineEdited {
  timeline: TimelineDetail;
  fixes: EditFix[];
  /** Có từ E1-ids; thiếu (máy chủ cũ) thì hoàn tác quay về đặt lại giá trị cũ. */
  event_ids?: EventRef[];
}

export interface SetTransitionOp {
  op: "set_transition";
  clip_index: number;
  transition: string;
}

/** Hoàn tác một thay đổi đã ghi: máy chủ tự đặt lại cả chuyển cảnh bị hạ theo (`RevertEventOp`). */
export interface RevertEventOp {
  op: "revert_event";
  event_id: string;
}

export type TransitionOp = SetTransitionOp | RevertEventOp;

export async function getFormatTransitions(format: string): Promise<FormatTransitions> {
  return apiRequest<FormatTransitions>(`/api/formats/${encodeURIComponent(format)}/transitions`);
}

/**
 * Đổi chuyển cảnh qua `set_transition` (hoặc hoàn tác qua `revert_event`); server trả bản đã chuẩn hoá, danh sách `fixes`
 * và mã các sự kiện vừa ghi (`event_ids`).
 */
export async function setTransitions(timelineId: string, ops: TransitionOp[]): Promise<TimelineEdited> {
  return apiRequest<TimelineEdited>(`/api/timelines/${encodeURIComponent(timelineId)}/edit`, {
    method: "PATCH",
    body: JSON.stringify({ ops }),
  });
}
