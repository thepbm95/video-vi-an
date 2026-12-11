/**
 * Phần thuần của panel "Thêm cảnh" (task U8): cảnh nào đã dùng, ảnh khung làm mốc cho cảnh AI, mẫu hoạt hoạ, câu báo lỗi.
 * Không có luật nào của máy chủ ở đây: máy chủ quyết cảnh nào được chèn, cảnh nào thiếu, gói nào tạo được.
 */
import type { JobOut, SourceDetail, TimelineDetail } from "@/lib/api";
import { ApiError } from "@/lib/api";
import { friendlyError, friendlyText } from "@/lib/labels";
import { ANIM_ERROR_TEXTS, ANIM_LOCK_CAROUSEL, ANIM_LOCK_PLACE, ANIM_REASON_FALLBACK, ANIM_UNAVAILABLE_TEXT, FLOW_ERROR_TEXTS } from "./addSceneText";
import type { AnimatedOptions, AnimatedTemplateInfo, FlowJob, TimelineFlowJobIn } from "./addSceneApi";

export type LineageClip = TimelineDetail["lineage"]["clips"][number];

/** Mã mọi cảnh đang có trong video, kể cả các ô của cảnh ghép: máy chủ không cho chèn cảnh trùng. */
export function usedSceneIds(clips: readonly LineageClip[]): Set<string> {
  const used = new Set<string>();
  for (const clip of clips) {
    used.add(clip.scene_id);
    for (const panel of clip.panels ?? []) used.add(panel.scene_id);
  }
  return used;
}

/** Số thứ tự (từ 1) của ảnh khung giữa, cùng cách máy chủ chọn khi không chỉ định (`(n + 1) // 2`). */
export const middleKeyframeNumber = (count: number): number => Math.floor((count + 1) / 2);

/** Ảnh khung giữa của một cảnh, hoặc null khi cảnh không có ảnh. */
export function middleKeyframe(urls: readonly string[] | null | undefined): string | null {
  const list = urls ?? [];
  return list.length === 0 ? null : (list[middleKeyframeNumber(list.length) - 1] ?? null);
}

/** Món đã xác minh của một kết quả tìm cảnh (`SceneHitOut.verified_dishes`): bỏ chuỗi rỗng và trùng. Không có thì rỗng, không bịa. */
export function verifiedDishesOf(hit: { verified_dishes?: readonly string[] | null } | null | undefined): string[] {
  const seen = new Set<string>();
  for (const name of hit?.verified_dishes ?? []) {
    const clean = name.trim();
    if (clean) seen.add(clean);
  }
  return [...seen];
}

/**
 * Chỗ chèn cảnh AI phải nằm giữa hai cảnh có sẵn (máy chủ: `1 <= insert_at <= số cảnh - 1`), để lấy ảnh đầu và ảnh cuối thật.
 */
export const isPlaceBetweenScenes = (clipCount: number, insertAt: number): boolean => insertAt >= 1 && insertAt <= clipCount - 1;

/** Làm tròn nửa về số chẵn như `round` của Python (máy chủ dùng nó để chọn ảnh khung). */
function roundHalfEven(value: number): number {
  const floor = Math.floor(value);
  const diff = value - floor;
  if (diff < 0.5) return floor;
  if (diff > 0.5) return floor + 1;
  return floor % 2 === 0 ? floor : floor + 1;
}

/**
 * Ảnh khung của cảnh `clip` gần thời điểm `atMs` của clip gốc, cùng cách máy chủ chọn
 * (flow.py `_nearest_keyframe`: ảnh khung rải đều từ đầu tới cuối cảnh). Null khi cảnh không có ảnh.
 */
function nearestKeyframePicture(clip: LineageClip, atMs: number): string | null {
  const urls = clip.scene?.keyframe_urls ?? [];
  if (!clip.scene || urls.length === 0) return null;
  const span = clip.scene.end_ms - clip.scene.start_ms;
  if (urls.length <= 1 || span <= 0) return urls[0] ?? null;
  const ratio = Math.min(Math.max((atMs - clip.scene.start_ms) / span, 0), 1);
  return urls[roundHalfEven(ratio * (urls.length - 1))] ?? null;
}

/** Một khung hình thật làm mốc: cảnh và ảnh để hiện (null khi cảnh chưa có ảnh khung). */
export interface PlaceFrame {
  sceneId: string;
  picture: string | null;
}

export interface PlaceFrames {
  start: PlaceFrame;
  end: PlaceFrame;
}

/**
 * Khung đầu và khung cuối của cảnh AI chèn ở vị trí `insertAt`: ảnh của cảnh ngay trước (gần chỗ cảnh đó kết thúc) và ngay sau
 * (gần chỗ cảnh đó bắt đầu). Máy chủ tự chọn hai ảnh này khi tạo gói; ở đây chỉ để cho chủ xem trước. Ngoài chỗ giữa hai cảnh: null.
 */
export function placeFrames(clips: readonly LineageClip[], insertAt: number): PlaceFrames | null {
  if (!isPlaceBetweenScenes(clips.length, insertAt)) return null;
  const before = clips[insertAt - 1];
  const after = clips[insertAt];
  return {
    start: { sceneId: before.scene_id, picture: nearestKeyframePicture(before, before.source_out_ms) },
    end: { sceneId: after.scene_id, picture: nearestKeyframePicture(after, after.source_in_ms) },
  };
}

/** Cả hai cảnh làm mốc phải có ảnh khung. */
export const placeFramesHavePictures = (frames: PlaceFrames): boolean => frames.start.picture !== null && frames.end.picture !== null;

/** Đọc gói chờ mỗi 4 giây sau khi gửi clip, tối đa 90 lần (6 phút): quá thời gian đó thì thôi, chủ bấm Làm mới. */
export const FLOW_POLL_MS = 4000;
export const FLOW_POLL_MAX = 90;

/**
 * Gói đã chèn cảnh vào video (máy chủ ghi `inserted` là mã các cảnh mới) mà video đang xem chưa có cảnh đó, và chưa xử lý lần nào:
 * nơi gọi nên đọc lại video. Gói đã xử lý (`handled`) không xét lại, kể cả khi chủ đã xoá cảnh khỏi video.
 */
export function jobsToApply(jobs: readonly FlowJob[], used: ReadonlySet<string>, handled: ReadonlySet<string>): FlowJob[] {
  return jobs.filter((job) => !handled.has(job.id) && (job.inserted ?? []).some((id) => !used.has(id)));
}

/** Nội dung `POST /timelines/{id}/flow-jobs`: `confirm_cost` luôn là true vì chỉ gọi sau khi người dùng đồng ý. */
export function buildTimelineFlowJobIn(insertAt: number, situation: string): TimelineFlowJobIn {
  return { insert_at: insertAt, situation, confirm_cost: true };
}

const VIETNAMESE_LETTER = /[ăâđêôơưàáạảãầấậẩẫằắặẳẵèéẹẻẽềếệểễìíịỉĩòóọỏõồốộổỗờớợởỡùúụủũừứựửữỳýỵỷỹ]/i;

/** Lỗi gọi API Flow thành câu tiếng Việt: lỗi biết trước dùng câu riêng, còn lại qua lọc từ cấm. */
export function apiErrorText(err: unknown, fallback: string): string {
  const code = err instanceof ApiError ? err.code : undefined;
  if (code !== undefined && Object.hasOwn(FLOW_ERROR_TEXTS, code)) return FLOW_ERROR_TEXTS[code];
  const text = friendlyError(err, fallback).text;
  // Chữ tiếng Anh của mạng hay máy ("Failed to fetch") không hiện ra: dùng câu dự phòng.
  return VIETNAMESE_LETTER.test(text) ? text : fallback;
}

/* ---------- Cảnh hoạt hoạ (J4: máy chủ trả mẫu và lý do thiếu; web không giữ danh sách mẫu riêng) ---------- */

/** Các độ dài máy chủ nhận (`AnimatedSceneIn.seconds`): dự phòng khi máy chủ chưa trả `seconds`. */
export const ANIMATION_SECONDS: readonly number[] = [2, 3, 5];

/** Đọc job và clip mỗi 2 giây sau khi bấm tạo, tối đa 150 lần (5 phút): quá thời gian đó thì thôi, cảnh (nếu dựng xong) nằm trong Kho. */
export const ANIM_POLL_MS = 2000;
export const ANIM_POLL_MAX = 150;

/** Độ dài mặc định: 3 giây nếu máy chủ nhận, không thì độ dài đầu tiên. */
export function defaultAnimSeconds(options: readonly number[]): number {
  return options.includes(3) ? 3 : (options[0] ?? 3);
}

/** Mẫu đầu tiên dựng được ngay (máy chủ báo `available`), hoặc null khi không mẫu nào dựng được. */
export function firstAvailableTemplate(options: Pick<AnimatedOptions, "templates">): AnimatedTemplateInfo | null {
  return options.templates.find((item) => item.available) ?? null;
}

/** Món cho mẫu cần chọn món: danh sách máy chủ trả, bỏ chuỗi rỗng và trùng. */
export function animDishesOf(template: Pick<AnimatedTemplateInfo, "dishes"> | null | undefined): string[] {
  const seen = new Set<string>();
  for (const name of template?.dishes ?? []) {
    const clean = name.trim();
    if (clean) seen.add(clean);
  }
  return [...seen];
}

export type AnimatedCandidate = NonNullable<AnimatedTemplateInfo["candidates"]>[number];

/** Các cảnh ứng viên của một món (máy chủ trả tối đa 12 mỗi món, tốt nhất trước, kể cả cảnh đã bỏ). */
export interface AnimCandidateGroup {
  dish: string;
  items: AnimatedCandidate[];
}

/**
 * Cảnh ứng viên của mẫu để hiện thành lưới thẻ, gom theo món: nhóm của món đang chọn (đủ cảnh) rồi các nhóm món khác nhưng
 * chỉ khi có cảnh đã bỏ, để chủ vẫn bấm "Dùng lại" được dù món đó tụt xuống dưới 2 cảnh và không còn trong ô chọn món.
 * `overrides` là lựa chọn vừa bấm mà máy chủ chưa đọc lại (mã cảnh -> đã bỏ hay chưa), đè lên cờ của máy chủ.
 */
export function animCandidateGroups(
  template: Pick<AnimatedTemplateInfo, "candidates"> | null | undefined,
  pickedDish: string,
  overrides: ReadonlyMap<string, boolean>
): AnimCandidateGroup[] {
  const byDish = new Map<string, AnimatedCandidate[]>();
  const seen = new Set<string>();
  for (const candidate of template?.candidates ?? []) {
    if (seen.has(candidate.scene_id)) continue;
    seen.add(candidate.scene_id);
    const items = byDish.get(candidate.dish) ?? [];
    items.push({ ...candidate, excluded: overrides.get(candidate.scene_id) ?? candidate.excluded });
    byDish.set(candidate.dish, items);
  }
  const groups = [...byDish].map(([dish, items]) => ({ dish, items }));
  const shown = groups.filter((group) => group.dish === pickedDish || group.items.some((item) => item.excluded));
  return [...shown.filter((group) => group.dish === pickedDish), ...shown.filter((group) => group.dish !== pickedDish)];
}

export type JobStep = { kind: "wait" } | { kind: "failed" } | { kind: "done"; sourceId: string };

/** Job dựng cảnh: chờ khi còn xếp hàng/đang chạy; xong khi có `result.source_id`; còn lại là lỗi. */
export function animJobStep(job: Pick<JobOut, "status" | "result">): JobStep {
  if (job.status === "queued" || job.status === "running") return { kind: "wait" };
  const id = job.status === "succeeded" ? job.result?.source_id : undefined;
  return typeof id === "string" && id !== "" ? { kind: "done", sourceId: id } : { kind: "failed" };
}

/** Clip hoạt hoạ trong Kho: chờ phân tích; sẵn sàng khi đã lập chỉ mục và có cảnh; lỗi khi bị chặn hoặc hỏng. */
export function animSourceStep(source: Pick<SourceDetail, "import_status" | "scenes">): "wait" | "ready" | "failed" {
  if (source.import_status === "failed" || source.import_status === "blocked") return "failed";
  const ready = source.import_status === "indexed" || source.import_status === "eligible";
  return ready && source.scenes.length > 0 ? "ready" : "wait";
}

/** Cảnh của clip hoạt hoạ để chèn vào video (đúng thứ tự), bỏ cảnh bị chặn và cảnh đã có trong video. */
export function animSceneIdsToInsert(source: Pick<SourceDetail, "scenes">, used: ReadonlySet<string>): string[] {
  return source.scenes.filter((scene) => !scene.blocked && !used.has(scene.id)).map((scene) => scene.id);
}

/** Mã lỗi của máy chủ (`ApiError.code`), đọc theo dạng đối tượng có `code` chuỗi. */
const errorCode = (err: unknown): string | undefined => {
  const code = typeof err === "object" && err !== null ? (err as { code?: unknown }).code : undefined;
  return typeof code === "string" ? code : undefined;
};

/**
 * Lỗi tạo cảnh hoạt hoạ thành câu tiếng Việt. Cờ tắt (`animated_disabled`) có câu riêng và khoá cả khối; mẫu thiếu nguồn
 * (`animated_unavailable`) giữ câu lý do của máy chủ nếu qua lọc từ cấm.
 */
export function animErrorText(err: unknown, fallback: string): string {
  const code = errorCode(err);
  if (code === "animated_unavailable") {
    const text = friendlyText(err instanceof Error ? err.message : null, ANIM_UNAVAILABLE_TEXT).text;
    return VIETNAMESE_LETTER.test(text) ? text : ANIM_UNAVAILABLE_TEXT;
  }
  if (code !== undefined && Object.hasOwn(ANIM_ERROR_TEXTS, code)) return ANIM_ERROR_TEXTS[code];
  return apiErrorText(err, fallback);
}

/**
 * Lý do một mẫu bị khoá, viết lại cho chủ quán: bỏ cụm nội bộ "Thiếu ở nguồn" (máy chủ gắn ở cuối câu), hai lý do hay gặp
 * đọc gọn theo đúng điều kiện của máy chủ (ảnh món bay 3D cần ít nhất 2 cảnh đã xác nhận đúng món và không dính chữ; thẻ địa chỉ
 * cần thông tin quán đã nhập ở Cài đặt). Lý do khác giữ câu của máy chủ.
 */
export function animLockReason(reason: string): string {
  const text = reason
    .replace(/^Thiếu ở nguồn:\s*/i, "")
    .replace(/[:.]?\s*Thiếu ở nguồn\.?\s*$/i, "")
    .trim();
  if (/hai cảnh đã xác nhận đúng món|cần ít nhất 2 cảnh thật đã xác nhận|mới có \d+ cảnh đã xác nhận/i.test(text)) return ANIM_LOCK_CAROUSEL;
  if (/thông tin nhà hàng trong Cài đặt|địa chỉ quán trong Cài đặt/i.test(text)) return ANIM_LOCK_PLACE;
  if (text === "") return ANIM_REASON_FALLBACK;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Máy chủ báo cờ cảnh hoạt hoạ tắt: khối bị khoá. */
export const isAnimatedDisabled = (err: unknown): boolean => errorCode(err) === "animated_disabled";
