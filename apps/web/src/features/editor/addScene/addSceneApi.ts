/**
 * Lời gọi API của panel "Thêm cảnh" (task U8). Kiểu lấy từ generated.ts. Test mock chính module này.
 * - Kho: `GET /scenes/search` (searchScenes có sẵn).
 * - Chèn cảnh: `PATCH /timelines/{id}/edit` với `insert_scene` (E1).
 * - Hoạt hoạ (J4): `GET /animated/templates` (mẫu dựng được hay thiếu nguồn), `POST /animated/scenes` (job nhập clip nguồn nhãn
 *   "Cảnh hoạt hoạ do máy dựng"), `POST|DELETE /animated/templates/{mẫu}/exclusions` ("Bỏ cảnh này" / "Dùng lại" của mẫu ảnh bay), rồi đọc job + clip nguồn tới khi có cảnh và chèn bằng `insertScenes`.
 * - Cảnh AI Flow: `GET /flow/options`, `GET|POST /timelines/{id}/flow-jobs` (W3: gói cho MỘT CHỖ trong video, máy chủ tự chèn
 *   cảnh sau khi nhập clip), rồi `POST /concepts/{id}/flow-jobs/{job}/import` và `.../cancel` (gói biết mã ý tưởng của nó).
 *   `GET /timelines/{id}` để đọc lại video khi cảnh đã được chèn.
 */
import {
  apiRequest,
  getJobDetail,
  getMimeTypeForFile,
  getSourceDetail,
  getTimelineDetail,
  searchScenes,
  type JobOut,
  type SceneHitOut,
  type SourceDetail,
  type TimelineDetail,
} from "@/lib/api";
import type { components } from "@/lib/generated";

export type TimelineEditOut = components["schemas"]["TimelineEditOut"];
export type FlowOptions = components["schemas"]["FlowOptionsOut"];
export type FlowSituation = components["schemas"]["FlowSituationOut"];
export type FlowJob = components["schemas"]["FlowJob"];
export type TimelineFlowJobIn = components["schemas"]["TimelineFlowJobIn"];
export type AnimatedOptions = components["schemas"]["AnimatedOptionsOut"];
export type AnimatedTemplateInfo = components["schemas"]["AnimatedTemplateOut"];
export type AnimatedSceneIn = components["schemas"]["AnimatedSceneIn"];
export type AnimatedExclusion = components["schemas"]["AnimatedExclusionOut"];

const KHO_LIMIT = 12;

/** Tìm cảnh trong Kho theo mô tả (tái dùng `searchScenes`). */
export async function searchLibrary(query: string): Promise<SceneHitOut[]> {
  return searchScenes({ q: query, limit: KHO_LIMIT });
}

/**
 * Chèn một cảnh của Kho vào video ở vị trí `index` (0 = đầu). `dishName` chỉ gửi khi chủ đã chọn một món trong danh sách món đã
 * xác minh của chính cảnh đó (`SceneHitOut.verified_dishes`); không có thì không gửi và máy chủ không thêm tên món.
 */
export async function insertScene(timelineId: string, sceneId: string, index: number, dishName?: string): Promise<TimelineEditOut> {
  const op = { op: "insert_scene", scene_id: sceneId, index, ...(dishName ? { dish_name: dishName } : {}) };
  return apiRequest<TimelineEditOut>(`/api/timelines/${encodeURIComponent(timelineId)}/edit`, {
    method: "PATCH",
    body: JSON.stringify({ ops: [op] }),
  });
}

export async function getFlowOptions(): Promise<FlowOptions> {
  return apiRequest<FlowOptions>("/api/flow/options");
}

/** Các gói Flow đã chuẩn bị cho những chỗ trong video này. */
export async function getTimelineFlowJobs(timelineId: string): Promise<FlowJob[]> {
  const out = await apiRequest<components["schemas"]["FlowJobsOut"]>(`/api/timelines/${encodeURIComponent(timelineId)}/flow-jobs`);
  return out.jobs;
}

/** Bản video hiện tại trên máy chủ (đọc lại sau khi cảnh AI được chèn). */
export async function getTimeline(timelineId: string): Promise<TimelineDetail> {
  return getTimelineDetail(timelineId);
}

/** Chuẩn bị gói Flow cho MỘT chỗ trong video. Chỉ gọi sau khi người dùng đã đồng ý dùng lượt (`confirm_cost: true`). */
export async function createTimelineFlowJob(timelineId: string, body: TimelineFlowJobIn): Promise<FlowJob> {
  return apiRequest<FlowJob>(`/api/timelines/${encodeURIComponent(timelineId)}/flow-jobs`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function cancelFlowJob(conceptId: string, jobId: string): Promise<FlowJob> {
  return apiRequest<FlowJob>(`/api/concepts/${encodeURIComponent(conceptId)}/flow-jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST",
  });
}

/** Clip chủ đã lưu từ Flow, gửi nguyên tệp làm thân yêu cầu (như `importSource`). */
export async function importFlowClip(conceptId: string, jobId: string, file: File): Promise<JobOut> {
  const contentType = getMimeTypeForFile(file) ?? file.type ?? "video/mp4";
  return apiRequest<JobOut>(`/api/concepts/${encodeURIComponent(conceptId)}/flow-jobs/${encodeURIComponent(jobId)}/import`, {
    method: "POST",
    headers: { "Content-Type": contentType },
    body: file,
  });
}

/** Mẫu hoạt hoạ máy chủ dựng được ngay, mẫu thiếu dữ liệu (kèm lý do) và cờ bật/tắt. */
export async function getAnimatedOptions(): Promise<AnimatedOptions> {
  return apiRequest<AnimatedOptions>("/api/animated/templates");
}

/** Xếp hàng dựng một cảnh hoạt hoạ (job nhập clip nguồn). Cờ tắt: lỗi 409 `animated_disabled`. */
export async function createAnimatedScene(body: AnimatedSceneIn): Promise<JobOut> {
  return apiRequest<JobOut>("/api/animated/scenes", { method: "POST", body: JSON.stringify(body) });
}

/** "Bỏ cảnh này": lấy một cảnh thật của Kho ra khỏi mẫu (hiện chỉ có mẫu ảnh bay); máy chủ không dựng cảnh đó nữa tới khi dùng lại. */
export async function excludeAnimatedScene(template: string, sceneId: string): Promise<AnimatedExclusion> {
  return apiRequest<AnimatedExclusion>(`/api/animated/templates/${encodeURIComponent(template)}/exclusions`, {
    method: "POST",
    body: JSON.stringify({ scene_id: sceneId }),
  });
}

/** "Dùng lại": hoàn tác "Bỏ cảnh này" (cảnh được dựng lại như trước). */
export async function restoreAnimatedScene(template: string, sceneId: string): Promise<AnimatedExclusion> {
  return apiRequest<AnimatedExclusion>(
    `/api/animated/templates/${encodeURIComponent(template)}/exclusions/${encodeURIComponent(sceneId)}`,
    { method: "DELETE" }
  );
}

/** Job dựng cảnh (đọc lặp tới khi xong). */
export async function getAnimatedJob(jobId: string): Promise<JobOut> {
  return getJobDetail(jobId);
}

/** Clip nguồn do job tạo (đọc lặp tới khi đã phân tích và có cảnh). */
export async function getAnimatedSource(sourceId: string): Promise<SourceDetail> {
  return getSourceDetail(sourceId);
}

/** Chèn nhiều cảnh của Kho vào video, cảnh đầu ở `index`, các cảnh sau nối liền theo thứ tự (một lần sửa, như Flow). */
export async function insertScenes(timelineId: string, sceneIds: readonly string[], index: number): Promise<TimelineEditOut> {
  const ops = sceneIds.map((sceneId, offset) => ({ op: "insert_scene", scene_id: sceneId, index: index + offset }));
  return apiRequest<TimelineEditOut>(`/api/timelines/${encodeURIComponent(timelineId)}/edit`, {
    method: "PATCH",
    body: JSON.stringify({ ops }),
  });
}
