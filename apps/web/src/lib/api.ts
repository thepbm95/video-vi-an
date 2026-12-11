import type { components } from "./generated";
import { getMusicMimeType, getVoiceMimeType } from "./audioTypes";

export type SourceOut = components["schemas"]["SourceOut"];
export type SourceDetail = components["schemas"]["SourceDetail"];
export type SourcePage = components["schemas"]["SourcePage"];
export type SourceStatus = components["schemas"]["SourceStatus"];
export type SceneOut = components["schemas"]["SceneOut"];
export type SceneHitOut = components["schemas"]["SceneHitOut"];
export type JobOut = components["schemas"]["JobOut"];
export type JobPage = components["schemas"]["JobPage"];
export type JobLogs = components["schemas"]["JobLogs"];
export type JobKind = components["schemas"]["JobKind"];
export type JobStatus = components["schemas"]["JobStatus"];
export type SessionOut = components["schemas"]["SessionOut"];
export type LoginIn = components["schemas"]["LoginIn"];
export type ImportIn = components["schemas"]["ImportIn"];

// Task 13 Types
export type ConceptOut = components["schemas"]["ConceptOut"];
export type GenerateIn = components["schemas"]["GenerateIn"];
export type SourceScopeIn = components["schemas"]["SourceScopeIn"];
export type VideoFormat = NonNullable<GenerateIn["format"]>;
export type ConceptApproveIn = components["schemas"]["ConceptApproveIn"];
// Bảng phân cảnh của ý tưởng và kiểm kho cảnh (giai đoạn B: S4, I4).
export type StoryboardOut = components["schemas"]["StoryboardOut"];
export type StoryboardShotOut = components["schemas"]["StoryboardShotOut"];
export type StoryboardCoverageOut = components["schemas"]["StoryboardCoverageOut"];
export type StoryboardReviewIn = components["schemas"]["StoryboardReviewIn"];
export type ShotReviewIn = components["schemas"]["ShotReviewIn"];
export type CoverageStateOut = components["schemas"]["CoverageStateOut"];
export type CoverageResolutionOut = components["schemas"]["CoverageResolutionOut"];
export type CoverageAction = components["schemas"]["CoverageResolutionIn"]["action"];
export type ClaimView = components["schemas"]["ClaimView"];
export type VoiceOut = components["schemas"]["VoiceOut"];
export type VoiceIn = components["schemas"]["VoiceIn"];
export type ReviewPage = components["schemas"]["ReviewPage"];
export type ReviewItem = components["schemas"]["ReviewItem"];
export type ReviewDetail = components["schemas"]["ReviewDetail"];
export type DecisionIn = components["schemas"]["DecisionIn"];
export type EditIn = components["schemas"]["EditIn"];
export type DecisionOut = components["schemas"]["DecisionOut"];
export type SnapshotOut = components["schemas"]["SnapshotOut"];
export type MenuItemOut = components["schemas"]["MenuItemOut"];
export type MusicOut = components["schemas"]["MusicOut"];
export type SettingsOut = components["schemas"]["SettingsOut"];
export type SettingsIn = components["schemas"]["SettingsIn"];
export type AiHealthOut = components["schemas"]["AiHealthOut"];
export type AiProviderName = "claude" | "codex" | "agy";
export type OkOut = components["schemas"]["OkOut"];
export type UploadOut = components["schemas"]["UploadOut"];
export type RestaurantInfoView = components["schemas"]["RestaurantInfoView"];
export type RestaurantDetails = components["schemas"]["RestaurantDetails"];
export type Branch = components["schemas"]["Branch"];
export type MusicImportIn = components["schemas"]["ImportIn"];
export type SettingError = components["schemas"]["SettingError"];
export type ValidationOut = components["schemas"]["ValidationOut"];
export type TimelineSummary = components["schemas"]["TimelineSummary"];
export type TimelinePage = components["schemas"]["TimelinePage"];
// Gợi ý dùng 3D ở đâu trên video đã duyệt (giai đoạn B: J3).
export type Suggestion3dOut = components["schemas"]["Suggestion3dOut"];
export type Suggestions3dOut = components["schemas"]["Suggestions3dOut"];
export type TimelineDeleted = components["schemas"]["TimelineDeleted"];
export type TimelineDetail = components["schemas"]["TimelineDetail"];
export type RenderIn = components["schemas"]["RenderIn"];
export type EditTextIn = components["schemas"]["EditTextIn"];
export type ClaimApproveIn =
  components["schemas"]["vian_studio__api__routes__claims__ApproveIn"];
export type RenderStatus = components["schemas"]["RenderStatus"];
export type ConceptStatus = components["schemas"]["ConceptStatus"];
export type TimelineValidationStatus = components["schemas"]["TimelineValidationStatus"];
export type LineageClip = components["schemas"]["LineageClip"];
export type FeedbackKind = components["schemas"]["FeedbackKind"];
export type FeedbackIn = components["schemas"]["FeedbackIn"];
export type FeedbackSceneIn = components["schemas"]["FeedbackSceneIn"];
export type FeedbackOut = components["schemas"]["FeedbackOut"];
export type FeedbackPage = components["schemas"]["FeedbackPage"];
export type FeedbackResult = components["schemas"]["FeedbackResult"];
export type DishClipOut = components["schemas"]["DishClipOut"];
export type DishClipPage = components["schemas"]["DishClipPage"];
export type DishClipDetail = components["schemas"]["DishClipDetail"];
export type DishSceneOut = components["schemas"]["DishSceneOut"];
export type DishLabelOut = components["schemas"]["DishLabelOut"];
export type DishLabelIn = components["schemas"]["DishLabelIn"];
export type DishLabelBatchIn = components["schemas"]["DishLabelBatchIn"];
export type DishSceneLabelIn = components["schemas"]["DishSceneLabelIn"];
export type DishLabelResult = components["schemas"]["DishLabelResult"];
export type DishLabelSummary = components["schemas"]["DishLabelSummary"];
export type DishSuggestionOut = components["schemas"]["DishSuggestionOut"];
export type DishFrameOut = components["schemas"]["DishFrameOut"];
export type DishClipStatusFilter = "all" | "todo" | "partial" | "reconfirm" | "done";

let cachedCsrfToken: string | null = null;

export function setCsrfToken(token: string | null) {
  cachedCsrfToken = token;
}

export class ApiError extends Error {
  status: number;
  detail?: string;
  code?: string;

  constructor(status: number, message: string, detail?: string, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

type UnauthorizedListener = () => void;
const unauthorizedListeners = new Set<UnauthorizedListener>();

export function subscribeUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener);
  return () => {
    unauthorizedListeners.delete(listener);
  };
}

export function notifyUnauthorized(): void {
  for (const listener of unauthorizedListeners) {
    try {
      listener();
    } catch {
      // Ignore listener error
    }
  }
}

/**
 * Clean request helper preserving server error messages and handling CSRF
 */
export async function apiRequest<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers || {});

  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }

  // Include CSRF token for state-changing HTTP methods
  const method = (options.method || "GET").toUpperCase();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    if (cachedCsrfToken) {
      headers.set("X-CSRF-Token", cachedCsrfToken);
    }
    if (!headers.has("Content-Type") && !(options.body instanceof FormData) && !(typeof Blob !== "undefined" && options.body instanceof Blob) && !(typeof ArrayBuffer !== "undefined" && options.body instanceof ArrayBuffer)) {
      headers.set("Content-Type", "application/json");
    }
  }

  // Use credentials: include for HttpOnly cookies
  const response = await fetch(endpoint, {
    ...options,
    headers,
    credentials: "include",
  });

  if (!response.ok) {
    let errorMsg = `Yêu cầu API thất bại (${response.status})`;
    let detail: string | undefined;
    let code: string | undefined;
    try {
      const errBody = await response.json();
      if (typeof errBody === "object" && errBody !== null) {
        if (errBody.error && typeof errBody.error === "object") {
          errorMsg = errBody.error.message || errorMsg;
          code = errBody.error.code;
          detail = errBody.error.code;
        } else if (errBody.detail) {
          if (typeof errBody.detail === "string") {
            errorMsg = errBody.detail;
            detail = errBody.detail;
          } else if (Array.isArray(errBody.detail)) {
            errorMsg = errBody.detail.map((d: any) => d.msg || JSON.stringify(d)).join(", ");
            detail = JSON.stringify(errBody.detail);
          }
        } else if (errBody.message) {
          errorMsg = String(errBody.message);
          detail = String(errBody.message);
        }
      }
    } catch {
      // Body not JSON
    }

    if (
      response.status === 401 &&
      !endpoint.includes("/api/auth/login") &&
      !endpoint.includes("/api/session")
    ) {
      notifyUnauthorized();
    }

    throw new ApiError(response.status, errorMsg, detail, code);
  }

  // Check if response is JSON
  const contentType = response.headers.get("content-type");
  if (contentType && contentType.includes("application/json")) {
    return (await response.json()) as T;
  }

  return (await response.text()) as unknown as T;
}

const post = <T>(path: string, body?: unknown) =>
  apiRequest<T>(path, { method: "POST", body: JSON.stringify(body) });
const put = <T>(path: string, body: unknown) =>
  apiRequest<T>(path, { method: "PUT", body: JSON.stringify(body) });

/** Append the truthy params as a query string (undefined, null, "", false and 0 are skipped). */
export function withQuery(path: string, params: Record<string, string | number | boolean | null | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, String(value));
  }
  const qs = query.toString();
  return qs ? `${path}?${qs}` : path;
}

/* ==================== Auth & Session ==================== */

export async function getSession(): Promise<SessionOut> {
  const session = await apiRequest<SessionOut>("/api/session");
  if (session.csrf_token) {
    setCsrfToken(session.csrf_token);
  }
  return session;
}

export async function login(payload: LoginIn): Promise<SessionOut> {
  const session = await post<SessionOut>("/api/auth/login", payload);
  if (session.csrf_token) {
    setCsrfToken(session.csrf_token);
  }
  return session;
}

export async function logout(): Promise<void> {
  await post<void>("/api/auth/logout");
  setCsrfToken(null);
}

/* ==================== Sources ==================== */

export async function getSources(params?: {
  platform?: string;
  status?: string;
  ready?: boolean;
  q?: string;
  newWithinDays?: number;
  limit?: number;
  offset?: number;
}): Promise<SourcePage> {
  return apiRequest<SourcePage>(
    withQuery("/api/sources", {
      platform: params?.platform,
      status: params?.status,
      ready: params?.ready,
      q: params?.q,
      new_within_days: params?.newWithinDays,
      limit: params?.limit,
      offset: params?.offset,
    })
  );
}

export async function getSourceDetail(sourceId: string): Promise<SourceDetail> {
  return apiRequest<SourceDetail>(`/api/sources/${sourceId}`);
}

export const ACCEPTED_VIDEO_TYPES = [
  "video/mp4",
  "video/quicktime",
  "video/webm",
  "video/x-m4v",
  "video/x-matroska",
] as const;

export const ACCEPTED_VIDEO_EXTENSIONS = [".mp4", ".mov", ".webm", ".m4v", ".mkv"] as const;

export function getMimeTypeForFile(file: File): string | null {
  const type = file.type ? file.type.toLowerCase().split(";")[0].trim() : "";
  if ((ACCEPTED_VIDEO_TYPES as readonly string[]).includes(type)) {
    return type;
  }
  const name = file.name.toLowerCase();
  if (name.endsWith(".mp4")) return "video/mp4";
  if (name.endsWith(".mov")) return "video/quicktime";
  if (name.endsWith(".webm")) return "video/webm";
  if (name.endsWith(".m4v")) return "video/x-m4v";
  if (name.endsWith(".mkv")) return "video/x-matroska";
  return null;
}

export async function computeFileHash(file: File | Blob): Promise<string> {
  const buffer = await file.arrayBuffer();
  const hashBuffer = await crypto.subtle.digest("SHA-256", buffer);
  const hashArray = Array.from(new Uint8Array(hashBuffer));
  return hashArray.map((b) => b.toString(16).padStart(2, "0")).join("");
}

export async function importSource(
  fileOrPayload: File | Blob | ImportIn,
  options?: { caption?: string; contentType?: string }
): Promise<JobOut> {
  if (typeof Blob !== "undefined" && fileOrPayload instanceof Blob) {
    const contentType =
      options?.contentType ||
      (fileOrPayload instanceof File ? getMimeTypeForFile(fileOrPayload) : null) ||
      fileOrPayload.type ||
      "video/mp4";

    return apiRequest<JobOut>(withQuery("/api/sources/import", { caption: options?.caption }), {
      method: "POST",
      headers: {
        "Content-Type": contentType,
      },
      body: fileOrPayload,
    });
  }

  return post<JobOut>("/api/sources/import", fileOrPayload);
}


export async function syncSources(): Promise<JobOut> {
  return post<JobOut>("/api/sources/sync");
}

export async function analyzeSource(sourceId: string): Promise<JobOut> {
  return post<JobOut>(`/api/sources/${sourceId}/analyze`);
}

/* ==================== Scene Search ==================== */

export async function searchScenes(params: {
  q: string;
  limit?: number;
  tag?: string;
  dish?: string;
  min_duration_ms?: number;
  max_duration_ms?: number;
  max_recent_uses?: number;
  min_quality?: number;
}): Promise<SceneHitOut[]> {
  const query = new URLSearchParams();
  query.set("q", params.q);
  if (params.limit) query.set("limit", String(params.limit));
  if (params.tag) query.set("tag", params.tag);
  if (params.dish) query.set("dish", params.dish);
  if (params.min_duration_ms !== undefined) query.set("min_duration_ms", String(params.min_duration_ms));
  if (params.max_duration_ms !== undefined) query.set("max_duration_ms", String(params.max_duration_ms));
  if (params.max_recent_uses !== undefined) query.set("max_recent_uses", String(params.max_recent_uses));
  if (params.min_quality !== undefined) query.set("min_quality", String(params.min_quality));

  return apiRequest<SceneHitOut[]>(`/api/scenes/search?${query.toString()}`);
}

/* ==================== Jobs ==================== */

export async function getJobs(params?: {
  status?: string;
  kind?: JobKind;
  limit?: number;
  offset?: number;
}): Promise<JobPage> {
  return apiRequest<JobPage>(
    withQuery("/api/jobs", {
      status: params?.status,
      kind: params?.kind,
      limit: params?.limit,
      offset: params?.offset,
    })
  );
}

export async function getJobDetail(jobId: string): Promise<JobOut> {
  return apiRequest<JobOut>(`/api/jobs/${jobId}`);
}

export async function getJobLogs(jobId: string): Promise<JobLogs> {
  return apiRequest<JobLogs>(`/api/jobs/${jobId}/logs`);
}

export async function retryJob(jobId: string): Promise<JobOut> {
  return post<JobOut>(`/api/jobs/${jobId}/retry`);
}

/* ==================== Dashboard Stats ==================== */

export interface JobStatusCounts {
  queued: number;
  running: number;
  succeeded: number;
  failed: number;
  total: number;
  /** Clip đang lỗi, đếm theo clip chứ không theo tác vụ. Chỉ có ở loại source_import. */
  failedClips?: number;
}

/** Exact job counts per status for each kind, in one request. A kind the API omits reads as zeros. */
export async function getJobCountsByKind(kinds: JobKind[]): Promise<Record<string, JobStatusCounts>> {
  const query = new URLSearchParams();
  kinds.forEach((kind) => query.append("kind", kind));
  const body = await apiRequest<Record<string, components["schemas"]["JobStatusCountsOut"]>>(
    `/api/jobs/counts?${query.toString()}`
  );
  return Object.fromEntries(
    kinds.map((kind) => {
      const { queued = 0, running = 0, succeeded = 0, failed = 0, failed_clips } = body[kind] ?? {};
      return [
        kind,
        {
          queued,
          running,
          succeeded,
          failed,
          total: queued + running + succeeded + failed,
          failedClips: failed_clips ?? undefined,
        },
      ];
    })
  );
}

/* ==================== Media Helpers ==================== */

export function getMediaUrl(assetId: string): string {
  if (!assetId) return "";
  if (assetId.startsWith("/api/media/")) return assetId;
  return `/api/media/${assetId}`;
}

/* ==================== Concepts & Planning ==================== */

export async function getConcepts(): Promise<ConceptOut[]> {
  return apiRequest<ConceptOut[]>("/api/concepts");
}

export async function generateConcepts(payload: GenerateIn): Promise<JobOut> {
  return post<JobOut>("/api/concepts/generate", payload);
}

export async function scriptConcept(conceptId: string): Promise<JobOut> {
  return post<JobOut>(`/api/concepts/${conceptId}/script`);
}

/** Bảng phân cảnh của một ý tưởng (404 khi ý tưởng chưa có bảng). */
export async function getStoryboard(conceptId: string): Promise<StoryboardOut> {
  return apiRequest<StoryboardOut>(`/api/concepts/${conceptId}/storyboard`);
}

/** Lập muộn bảng phân cảnh cho ý tưởng mới đề xuất (xếp việc cho AI). */
export async function createStoryboard(conceptId: string): Promise<JobOut> {
  return post<JobOut>(`/api/concepts/${conceptId}/storyboard`);
}

/** Lưu cả bản duyệt (Hợp / Đổi + góp ý): thay bản đã lưu. */
export async function putStoryboardReview(conceptId: string, review: StoryboardReviewIn): Promise<StoryboardOut> {
  return put<StoryboardOut>(`/api/concepts/${conceptId}/storyboard-review`, review);
}

/** "Gửi AI chỉnh ý tưởng": AI lập lại bảng phân cảnh theo bản duyệt đã lưu. */
export async function reviseStoryboard(conceptId: string): Promise<JobOut> {
  return post<JobOut>(`/api/concepts/${conceptId}/storyboard/revise`);
}

/**
 * Lưu quyết định của chủ về một chip gợi ý 3D / Flow: `used` true = "Dùng", false = "Bỏ qua" hoặc "Hoàn tác". Chỉ lưu
 * quyết định (Flow "Dùng" không tạo việc). Trả bảng phân cảnh mới.
 */
export async function putSuggestionUse(
  conceptId: string,
  shotIndex: number,
  suggestionIndex: number,
  used: boolean
): Promise<StoryboardOut> {
  return put<StoryboardOut>(`/api/concepts/${conceptId}/storyboard/suggestions/${shotIndex}/${suggestionIndex}`, { used });
}

/** Gợi ý hiệu ứng 3D đã lưu cho video (không hỏi AI). */
export async function getSuggestions3d(timelineId: string): Promise<Suggestions3dOut> {
  return apiRequest<Suggestions3dOut>(`/api/timelines/${timelineId}/ai-suggestions`);
}

/** Chủ thấy kịch bản ổn: cho phép gợi ý 3D trước khi có bản dựng duyệt. Làm một lần; 409 khi kịch bản còn mục cần xem. */
export async function approveScriptFor3d(timelineId: string): Promise<Suggestions3dOut> {
  return post<Suggestions3dOut>(`/api/timelines/${timelineId}/script-approved`);
}

/** Hỏi AI chỗ hợp dùng 3D. Hỏi một lần: hỏi lại thì máy chủ trả bản đã lưu. 409: chưa duyệt hoặc 3D đang tắt. */
export async function askSuggestions3d(timelineId: string): Promise<Suggestions3dOut> {
  return post<Suggestions3dOut>(`/api/timelines/${timelineId}/ai-suggestions`);
}

/** "Dùng" một gợi ý 3D: máy chủ ghi hiệu ứng lên một bản sao của video đã duyệt. */
export async function acceptSuggestion3d(timelineId: string, index: number): Promise<Suggestions3dOut> {
  return post<Suggestions3dOut>(`/api/timelines/${timelineId}/ai-suggestions/${index}/accept`);
}

/** "Bỏ qua" một gợi ý 3D: chỉ ghi quyết định, video không đổi. */
export async function rejectSuggestion3d(timelineId: string, index: number): Promise<Suggestions3dOut> {
  return post<Suggestions3dOut>(`/api/timelines/${timelineId}/ai-suggestions/${index}/reject`);
}

/** "Gửi AI chỉnh ý tưởng" khi ý tưởng chưa có bảng: AI sửa chính ý tưởng đó theo góp ý (không tạo ý mới). */
export async function reviseIdea(conceptId: string, note: string): Promise<JobOut> {
  return post<JobOut>(`/api/concepts/${conceptId}/revise-idea`, { note });
}

/** "OK, chuyển sang biên tập": duyệt bảng và xếp việc viết kịch bản. */
export async function approveStoryboard(conceptId: string): Promise<JobOut> {
  return post<JobOut>(`/api/concepts/${conceptId}/approve`);
}

/** Kho clip phủ được những cảnh nào của ý tưởng (cả ý chưa có bảng). */
export async function getCoverage(conceptId: string): Promise<CoverageStateOut> {
  return apiRequest<CoverageStateOut>(`/api/concepts/${conceptId}/coverage`);
}

/** Chọn cách bù cảnh thiếu. Flow chỉ chạy khi `confirmCost` (đã hỏi chủ). */
export async function resolveCoverage(
  conceptId: string,
  action: CoverageAction,
  confirmCost = false
): Promise<CoverageResolutionOut> {
  return post<CoverageResolutionOut>(`/api/concepts/${conceptId}/coverage-resolution`, {
    action,
    confirm_cost: confirmCost,
  });
}

/** Kiểm kho lại (không gọi AI), sau khi đã nhập thêm clip. */
export async function recheckCoverage(conceptId: string): Promise<CoverageStateOut> {
  return post<CoverageStateOut>(`/api/concepts/${conceptId}/recheck`);
}

export async function approveConceptReview(
  timelineId: string,
  payload: ConceptApproveIn
): Promise<OkOut> {
  return post<OkOut>(`/api/timelines/${timelineId}/concept-review/approve`, payload);
}

// archived=true lists the kho (scripts put aside); the default lists the scripts in the library.
export async function getTimelines(params?: {
  limit?: number;
  offset?: number;
  archived?: boolean;
}): Promise<TimelinePage> {
  return apiRequest<TimelinePage>(
    withQuery("/api/timelines", { limit: params?.limit, offset: params?.offset, archived: params?.archived })
  );
}

export async function getTimelineDetail(timelineId: string): Promise<TimelineDetail> {
  return apiRequest<TimelineDetail>(`/api/timelines/${timelineId}`);
}

const AUDIO_EXTENSION_TYPES: Record<string, string> = {
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
  ".m4a": "audio/mp4",
  ".aac": "audio/aac",
  ".ogg": "audio/ogg",
  ".flac": "audio/flac",
  ".webm": "audio/webm",
};

/** Content type to declare for a recording: the browser's audio type, else by extension. */
export function audioMimeTypeFor(file: File | Blob): string {
  const declared = file.type ? file.type.toLowerCase().split(";")[0].trim() : "";
  if (declared.startsWith("audio/")) return declared;
  const name = file instanceof File ? file.name.toLowerCase() : "";
  const ext = Object.keys(AUDIO_EXTENSION_TYPES).find((e) => name.endsWith(e));
  return ext ? AUDIO_EXTENSION_TYPES[ext] : declared || "audio/mpeg";
}

/**
 * Upload the owner's voice-over recording of a draft (raw audio body, like source import).
 * Returns the upload id that `renderScript` takes as `voiceover_upload_id`.
 */
export async function uploadVoiceover(
  timelineId: string,
  file: File | Blob
): Promise<UploadOut> {
  const contentType = audioMimeTypeFor(file);
  return apiRequest<UploadOut>(`/api/timelines/${timelineId}/voiceover`, {
    method: "POST",
    headers: { "Content-Type": contentType },
    body: file,
  });
}

export async function getClaims(timelineId: string): Promise<ClaimView[]> {
  return apiRequest<ClaimView[]>(`/api/timelines/${timelineId}/claims`);
}

export async function approveClaim(
  timelineId: string,
  index: number,
  payload?: ClaimApproveIn | null
): Promise<ClaimView[]> {
  return post<ClaimView[]>(`/api/timelines/${timelineId}/claims/${index}/approve`, payload || {});
}

export async function editClaim(
  timelineId: string,
  index: number,
  payload: EditIn
): Promise<ClaimView[]> {
  return put<ClaimView[]>(`/api/timelines/${timelineId}/claims/${index}`, payload);
}

export async function renderScript(
  scriptId: string,
  payload?: RenderIn
): Promise<JobOut> {
  return post<JobOut>(`/api/scripts/${scriptId}/render`, payload || {});
}

/* ==================== Voices & TTS ==================== */

export async function getVoices(): Promise<VoiceOut[]> {
  return apiRequest<VoiceOut[]>("/api/voices/samples");
}

/** Every registered voice (active or not), for the settings page. */
export async function listVoices(): Promise<VoiceOut[]> {
  return apiRequest<VoiceOut[]>("/api/voices");
}

export async function registerVoice(payload: VoiceIn): Promise<VoiceOut> {
  return post<VoiceOut>("/api/voices", payload);
}

/** Raw-body sample upload; the worker normalizes it and the voice must be activated again. */
export async function uploadVoiceSample(profileId: string, file: File): Promise<JobOut> {
  const contentType = getVoiceMimeType(file);
  if (!contentType) {
    throw new Error("Định dạng âm thanh không được hỗ trợ");
  }
  return apiRequest<JobOut>(`/api/voices/${profileId}/sample`, {
    method: "POST",
    headers: { "Content-Type": contentType },
    body: file,
  });
}

export async function activateVoice(profileId: string): Promise<VoiceOut> {
  return post<VoiceOut>(`/api/voices/${profileId}/activate`);
}

export async function deactivateVoice(profileId: string): Promise<VoiceOut> {
  return post<VoiceOut>(`/api/voices/${profileId}/deactivate`);
}

/* ==================== Reviews & Approval ==================== */

export async function getReviews(params?: {
  status?: string;
  limit?: number;
  offset?: number;
}): Promise<ReviewPage> {
  return apiRequest<ReviewPage>(withQuery("/api/reviews", { status: params?.status, limit: params?.limit, offset: params?.offset }));
}

export async function getReviewDetail(renderId: string): Promise<ReviewDetail> {
  return apiRequest<ReviewDetail>(`/api/reviews/${renderId}`);
}

export function getReviewVideoUrl(renderId: string): string {
  return `/api/reviews/${renderId}/video`;
}

export function getReviewCaptionUrl(renderId: string): string {
  return `/api/reviews/${renderId}/caption`;
}

export function getReviewCoverUrl(renderId: string): string {
  return `/api/reviews/${renderId}/cover`;
}

export async function approveReview(
  renderId: string,
  payload?: DecisionIn
): Promise<DecisionOut> {
  return post<DecisionOut>(`/api/reviews/${renderId}/approve`, payload ?? {});
}

export async function rejectReview(
  renderId: string,
  payload: DecisionIn
): Promise<DecisionOut> {
  return post<DecisionOut>(`/api/reviews/${renderId}/reject`, payload);
}

export async function reviseReview(
  renderId: string,
  payload: DecisionIn
): Promise<DecisionOut> {
  return post<DecisionOut>(`/api/reviews/${renderId}/revise`, payload);
}

/* ==================== Menu ==================== */

/** Import the owner menu file (raw JSON body). The server imports AND approves it in one step. */
export async function importMenuFile(file: File | Blob): Promise<SnapshotOut> {
  return apiRequest<SnapshotOut>("/api/brand/menu", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: file,
  });
}

/** Dishes of the approved snapshot: the only menu scripts may use. */
export async function getMenuItems(): Promise<MenuItemOut[]> {
  return apiRequest<MenuItemOut[]>("/api/brand/menu-items");
}

/* ==================== Music Management ==================== */

export async function getMusicList(): Promise<MusicOut[]> {
  return apiRequest<MusicOut[]>("/api/music");
}

/** Raw-body upload into the music inbox; it becomes a library track only through importMusic. */
export async function uploadMusicFile(file: File): Promise<UploadOut> {
  const contentType = getMusicMimeType(file);
  if (!contentType) {
    throw new Error("Định dạng nhạc không được hỗ trợ");
  }
  return apiRequest<UploadOut>("/api/music/uploads", {
    method: "POST",
    headers: { "Content-Type": contentType },
    body: file,
  });
}

export async function importMusic(payload: MusicImportIn): Promise<JobOut> {
  return post<JobOut>("/api/music", payload);
}

export async function approveMusic(
  musicId: string,
  payload: { rights_note: string }
): Promise<MusicOut> {
  return post<MusicOut>(`/api/music/${musicId}/approve`, payload);
}

export async function retireMusic(musicId: string): Promise<MusicOut> {
  return post<MusicOut>(`/api/music/${musicId}/retire`);
}

/* ==================== Settings ==================== */

export async function getSettings(): Promise<SettingsOut> {
  return apiRequest<SettingsOut>("/api/settings");
}

/** Dry run of PUT /api/settings: reports per-key errors and the normalized values. */
export async function validateSettings(payload: SettingsIn): Promise<ValidationOut> {
  return post<ValidationOut>("/api/settings/validate", payload);
}

/** "Kiểm tra kết nối": version and login of the AI tool (no model call). Without `provider`, the one in force. */
export async function getAiHealth(provider?: AiProviderName): Promise<AiHealthOut> {
  const query = provider ? `?provider=${encodeURIComponent(provider)}` : "";
  return apiRequest<AiHealthOut>(`/api/settings/ai/health${query}`);
}

export async function updateSettings(
  payload: SettingsIn
): Promise<SettingsOut> {
  return put<SettingsOut>("/api/settings", payload);
}


export async function editTimelineText(
  timelineId: string,
  payload: EditTextIn
): Promise<TimelineDetail> {
  return apiRequest<TimelineDetail>(`/api/timelines/${timelineId}/text`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

// Marks a script as picked by the owner ("kịch bản được chọn") or clears the mark.
export async function setTimelineFeatured(
  timelineId: string,
  featured: boolean
): Promise<TimelineSummary> {
  return put<TimelineSummary>(`/api/timelines/${timelineId}/featured`, { featured });
}

// Kịch bản chưa dựng: cất vào kho (lấy lại được), lấy lại từ kho, xoá hẳn (không lấy lại được).
export async function archiveTimeline(timelineId: string): Promise<TimelineSummary> {
  return post<TimelineSummary>(`/api/timelines/${timelineId}/archive`);
}

export async function unarchiveTimeline(timelineId: string): Promise<TimelineSummary> {
  return post<TimelineSummary>(`/api/timelines/${timelineId}/unarchive`);
}

export async function deleteTimeline(timelineId: string): Promise<TimelineDeleted> {
  return post<TimelineDeleted>(`/api/timelines/${timelineId}/delete`);
}

/* ==================== Báo sai & Bài học ==================== */

export async function reportTimeline(timelineId: string, payload: FeedbackIn): Promise<FeedbackResult> {
  return post<FeedbackResult>(`/api/timelines/${timelineId}/feedback`, payload);
}

export async function getFeedback(params?: { limit?: number; offset?: number }): Promise<FeedbackPage> {
  return apiRequest<FeedbackPage>(withQuery("/api/feedback", { limit: params?.limit, offset: params?.offset }));
}

export async function retireFeedback(feedbackId: string): Promise<FeedbackOut> {
  return post<FeedbackOut>(`/api/feedback/${feedbackId}/retire`);
}

/* ==================== Cài đặt > Thông tin nhà hàng (thẻ kết thúc) ==================== */

export async function getRestaurantInfo(): Promise<RestaurantInfoView> {
  return apiRequest<RestaurantInfoView>("/api/restaurant-info");
}

export async function saveRestaurantInfo(details: RestaurantDetails): Promise<RestaurantInfoView> {
  return put<RestaurantInfoView>("/api/restaurant-info", details);
}

export async function uploadRestaurantMap(file: File): Promise<UploadOut> {
  return apiRequest<UploadOut>("/api/restaurant-info/map", {
    method: "POST",
    headers: { "Content-Type": file.type === "image/jpeg" ? "image/jpeg" : "image/png" },
    body: file,
  });
}

/* ==================== Xác nhận món (nhãn món do chủ quán xác nhận) ==================== */

export async function getDishLabelSummary(): Promise<DishLabelSummary> {
  return apiRequest<DishLabelSummary>("/api/dish-labels/summary");
}

export async function getDishClips(params?: {
  status?: DishClipStatusFilter;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<DishClipPage> {
  return apiRequest<DishClipPage>(
    withQuery("/api/dish-labels/clips", {
      status: params?.status,
      q: params?.q,
      limit: params?.limit,
      offset: params?.offset,
    })
  );
}

export async function getDishClipDetail(sourceId: string): Promise<DishClipDetail> {
  return apiRequest<DishClipDetail>(`/api/dish-labels/clips/${sourceId}`);
}

export async function confirmClipDish(sourceId: string, payload: DishLabelIn): Promise<DishLabelResult> {
  return put<DishLabelResult>(`/api/dish-labels/clips/${sourceId}`, payload);
}

export async function clearClipDish(sourceId: string): Promise<DishLabelResult> {
  return apiRequest<DishLabelResult>(`/api/dish-labels/clips/${sourceId}`, { method: "DELETE" });
}

export async function confirmSceneDish(sceneId: string, payload: DishLabelIn): Promise<DishLabelResult> {
  return put<DishLabelResult>(`/api/dish-labels/scenes/${sceneId}`, payload);
}

export async function clearSceneDish(sceneId: string): Promise<DishLabelResult> {
  return apiRequest<DishLabelResult>(`/api/dish-labels/scenes/${sceneId}`, { method: "DELETE" });
}

/** Atomic: set the dish of several scenes of one clip in one go. */
export async function confirmClipScenes(sourceId: string, payload: DishLabelBatchIn): Promise<DishLabelResult> {
  return put<DishLabelResult>(`/api/dish-labels/clips/${sourceId}/scenes`, payload);
}
