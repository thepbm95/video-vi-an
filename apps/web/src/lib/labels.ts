import type { ConceptStatus, FeedbackKind, JobOut, RenderStatus, VideoFormat } from "@/lib/api";

/* The one place for every word the staff sees (spec "Từ ngữ"). Every page imports from here. */

export const PILLAR_LABELS: Record<string, string> = {
  food_craving: "Món ăn",
  brand_story: "Câu chuyện nhà hàng",
  trend: "Xu hướng",
};

export function pillarLabel(pillar: string | null | undefined): string {
  if (!pillar) return "";
  return PILLAR_LABELS[pillar] ?? "Chủ đề khác";
}

/* ---- Kiểu video (same names as apps/api/src/vian_studio/planning/formats.py; a pytest checks) ---- */

export const AI_CHOICE_LABEL = "Để AI chọn";
export const AI_CHOICE_DESCRIPTION = "AI chọn kiểu lâu chưa làm, hợp với clip đang có.";
export const THEME_FOLLOWS_FORMAT_TEXT = "Chủ đề đi theo kiểu video đã chọn.";

export const VIDEO_FORMAT_ORDER: readonly VideoFormat[] = ["story", "top3", "slow_closeup", "kitchen", "guest_pov", "space", "fast_montage"];

export const VIDEO_FORMAT_NAMES: Record<VideoFormat, string> = {
  story: "Kể chuyện món",
  top3: "Top 3 món",
  slow_closeup: "Cận cảnh chậm",
  kitchen: "Hậu trường bếp",
  guest_pov: "Góc nhìn khách",
  space: "Không gian nhà hàng",
  fast_montage: "Nhanh dồn dập",
};

export const VIDEO_FORMAT_DESCRIPTIONS: Record<VideoFormat, string> = {
  story: "Kể chuyện một món từ lúc chuẩn bị tới lúc lên mâm và được thưởng thức.",
  top3: "Giới thiệu 3 món khác nhau, mỗi món một đoạn có tên món.",
  slow_closeup: "Cận cảnh chậm từng chi tiết món ăn, ít chữ.",
  kitchen: "Hậu trường bếp: các bước làm món, kiểu “bạn có biết”.",
  guest_pov: "Đi theo góc nhìn của khách: tới quán, vào bàn, món lên, thưởng thức.",
  space: "Không gian và không khí nhà hàng, bàn ăn, mâm cơm.",
  fast_montage: "Nhiều cảnh món ăn cắt nhanh liên tục, video ngắn 15–20 giây.",
};

export function formatLabel(key: string | null | undefined): string {
  if (!key || !Object.hasOwn(VIDEO_FORMAT_NAMES, key)) return "";
  return VIDEO_FORMAT_NAMES[key as VideoFormat];
}

/* ---- Nguồn clip and the "Tự chọn clip" dialog (step ①) ---- */

export const SOURCE_CHOICE_LABELS = {
  all: "Tất cả clip",
  new: "Chỉ clip mới",
  mixed: "Mới + cũ (ưu tiên mới)",
  pick: "Tự chọn clip",
  prefix: "Chỉ một đợt clip (tên tệp bắt đầu bằng…)",
} as const;

export const PICK_REASON_TEXT = "Chưa chọn clip nào: bấm “Chọn clip” ở Nguồn clip để chọn ít nhất một clip.";
export const CLIP_LIST_FAILED_TEXT = "Chưa tải được danh sách clip.";
export const CLIP_LIST_LOADING_TEXT = "Đang tải danh sách clip…";
export const CLIP_LIST_NO_MATCH_TEXT = "Không có clip nào khớp.";
export const CLIP_LIST_EMPTY_TEXT = "Chưa có clip nào xử lý xong. Vào Kho clip để nhập clip.";
export const UNNAMED_CLIP_LABEL = "Clip không tên";

export type VideoStatus = "rendering" | "awaiting" | "needs_fix" | "approved" | "rejected" | "failed";

export const VIDEO_STATUS_LABELS: Record<VideoStatus, string> = {
  rendering: "Đang dựng",
  awaiting: "Chờ duyệt",
  needs_fix: "Cần sửa",
  approved: "Đã duyệt",
  rejected: "Bị từ chối",
  failed: "Lỗi khi dựng",
};

export const NOT_RENDERED_LABEL = "Chưa dựng";

export const IN_FLIGHT_STATUSES: readonly RenderStatus[] = [
  "queued",
  "rendering_preview",
  "technical_qc",
  "rendering_review",
  "editorial_qc",
];

export function videoStatus(status: RenderStatus | null | undefined): VideoStatus | null {
  if (!status) return null;
  if (IN_FLIGHT_STATUSES.includes(status)) return "rendering";
  switch (status) {
    case "awaiting_human_review":
      return "awaiting";
    case "revision_requested":
      return "needs_fix";
    case "approved":
      return "approved";
    case "rejected":
      return "rejected";
    case "failed":
      return "failed";
    default:
      return null;
  }
}

export function videoStatusLabel(status: RenderStatus | null | undefined): string {
  const value = videoStatus(status);
  return value ? VIDEO_STATUS_LABELS[value] : NOT_RENDERED_LABEL;
}

// In the order the worker goes through them: each draft is rendered once, then checked.
// ("rendering_preview" stays in IN_FLIGHT_STATUSES: a render left there by an older version.)
const RENDER_STAGES: readonly (readonly [RenderStatus, string])[] = [
  ["queued", "Đang chờ tới lượt dựng"],
  ["rendering_review", "Đang dựng bản đầy đủ"],
  ["technical_qc", "AI đang kiểm tra hình và tiếng"],
  ["editorial_qc", "AI đang xem lại nội dung"],
];

export const RENDER_STAGE_COUNT = RENDER_STAGES.length;

export interface RenderProgress {
  step: number;
  total: number;
  label: string;
}

/** Stage-based progress: the API reports a stage, not a percentage ("Thiếu ở API"). */
export function renderProgress(status: RenderStatus | null | undefined): RenderProgress | null {
  const index = RENDER_STAGES.findIndex(([stage]) => stage === status);
  if (index < 0) return null;
  return { step: index + 1, total: RENDER_STAGE_COUNT, label: RENDER_STAGES[index][1] };
}

/** Why an idea has no script, from the status the API returns (never a code). */
export function ideaReason(status: ConceptStatus, hasScript: boolean): string | null {
  if (hasScript) return null;
  switch (status) {
    case "proposed":
      return "Chưa có kịch bản. Bấm “Viết kịch bản” để AI viết.";
    case "scripting":
      return "AI đang viết kịch bản cho ý tưởng này.";
    case "rejected":
      return "Ý tưởng này đã bị loại nên không viết kịch bản được.";
    case "archived":
      return "Ý tưởng này đã được cất đi.";
    default:
      return "Ý tưởng này chưa có kịch bản.";
  }
}

/* ---- Ba bước của màn biên tập (H3): thanh trên và thẻ "Hướng dẫn lần đầu" cùng đọc hai hằng này ---- */

export const EDITOR_STEPS = ["Xem cảnh và sửa chữ", "Đánh dấu và gửi AI sửa", "Dựng thử và chốt duyệt"] as const;

/** Gợi ý một câu cho từng bước, cùng thứ tự với EDITOR_STEPS (chữ Hydrogen viết, Opus duyệt). */
export const EDITOR_STEP_HINTS = [
  "Bấm từng cảnh để xem hình, hoặc mở Lời & chữ để chỉnh câu chữ trên video.",
  "Chọn Đổi cảnh hoặc Bỏ cảnh ở chỗ chưa ưng rồi bấm Gửi AI sửa tất cả ở góc dưới.",
  "Sang màn Dựng & duyệt để xác nhận tên món, dựng bản xem thử rồi chốt duyệt tải về.",
] as const;

/* ---- Banned words (spec "Danh sách cấm ở giao diện thường") ---- */

export const BANNED_WORDS: readonly (readonly [string, RegExp])[] = [
  ["concept", /\bconcepts?\b/i],
  ["claim", /\bclaims?\b/i],
  ["job", /\bjobs?\b/i],
  ["QC", /\bQC\b/],
  ["verdict", /\bverdicts?\b/i],
  ["evidence", /\bevidence\b/i],
  ["CSRF", /\bCSRF\b/i],
  ["cookie", /\bcookies?\b/i],
  [".env", /\.env\b/i],
  [".ps1", /\.ps1\b/i],
  ["127.0.0.1", /127\.0\.0\.1/],
  ["proxy", /\bproxy\b/i],
  ["tunnel", /\btunnel\b/i],
  ["SHA-256", /SHA-?256/i],
  ["vector", /\bvectors?\b/i],
  ["timeline", /\btimelines?\b/i],
  ["storyboard", /\bstoryboards?\b/i],
  ["Semantic", /\bsemantic\b/i],
  ["JSON", /\bjson\b/i],
  ["mã tác vụ", /mã (tác vụ|tiến trình)/i],
  ["mã băm", /mã băm/i],
  ["chỉ mục", /chỉ mục/i],
  ["file", /\bfiles?\b/i],
  ["[khoá]", /\[[a-z][a-z0-9_]*\]/i],
];

export function findBannedWords(text: string): string[] {
  return BANNED_WORDS.filter(([, pattern]) => pattern.test(text)).map(([word]) => word);
}

/* ---- Server messages → plain Vietnamese ---- */

export const MENU_SETTINGS_HREF = "/settings#menu";
export const MENU_MISSING_TEXT =
  "Chưa có menu đã duyệt nên chưa lên ý tưởng hay dựng video được. Vào Cài đặt > Menu món để nhập menu.";

/* Giới hạn số từ của Chữ mở đầu. Trùng MAX_HOOK_WORDS ở apps/api/src/vian_studio/planning/schemas.py;
   API không công bố hằng số này ("Thiếu ở API") nên phải chép tay và giữ cho khớp. */
export const HOOK_MAX_WORDS = 14;

const ERROR_TEXT_BY_CODE: Record<string, string> = {
  end_card_too_long: "Thông tin quá dài, không vừa thẻ kết thúc. Hãy viết ngắn lại tên, địa chỉ hoặc lời mời.",
  map_not_found: "Ảnh bản đồ chưa tải lên xong. Chọn lại ảnh.",
  invalid_image: "Ảnh bản đồ phải là ảnh PNG hoặc JPG mở được.",
  feedback_reason_required: "Hãy ghi lý do báo sai.",
  feedback_reason_too_long: "Lý do dài quá 1000 ký tự. Hãy viết ngắn lại.",
  feedback_scenes_required: "Hãy chọn ít nhất một cảnh sai trên dải cảnh.",
  feedback_scene_not_in_script: "Có cảnh không thuộc kịch bản này. Mở lại kịch bản rồi chọn lại cảnh.",
  feedback_scene_missing: "Có cảnh đã bị xoá khỏi kho nên không báo được.",
  feedback_dish_required: "Với mỗi cảnh sai món, hãy chọn món đúng hoặc “Không rõ”.",
  feedback_dish_not_on_menu: "Món đúng phải là món trong menu đã duyệt.",
  feedback_same_dish: "Món sai và món đúng đang trùng nhau.",
  redo_bad_idea: "Ý tưởng không hợp thì làm lại cũng ra đúng ý tưởng đó. Muốn ý tưởng khác: tạo ý tưởng mới ở bước ①.",
  redo_unavailable: "Kịch bản này không làm lại được vì ý tưởng cũ thiếu dữ liệu. Hãy tạo ý tưởng mới ở bước ①.",
  script_approved: "Kịch bản này đã có video được duyệt nên không xoá được. Bạn vẫn có thể “Chỉ gửi” để hệ thống học.",
  script_rendering: "Video của kịch bản này đang được dựng; chờ dựng xong rồi mới xoá.",
  script_voiceover_pending: "Lời đọc của kịch bản này đang được làm; chờ xong rồi mới xoá.",
  script_revision_pending: "Kịch bản này đang được viết lại theo “Yêu cầu sửa”; chờ viết xong rồi mới xoá.",
  brand_menu_missing: MENU_MISSING_TEXT,
  concept_needs_review: "Ý tưởng này cần bạn bấm “Đồng ý” ở khung “Cần bạn xác nhận” trước khi dựng.",
  claims_need_review: "Còn món cần xác nhận ở khung “Cần bạn xác nhận” trước khi dựng.",
  claim_not_flagged: "Món này không cần xác nhận nữa.",
  render_in_progress: "Video này đang được dựng; chờ dựng xong rồi mới dựng lại.",
  render_state: "Video này đã dựng xong và đang chờ duyệt hoặc đã duyệt.",
  timeline_approved: "Video đã được duyệt nên không sửa chữ được nữa.",
  concept_not_proposed: "Ý tưởng này đã có kịch bản hoặc đang được viết.",
  job_active: "Việc này đang chạy, chưa thử lại được.",
  // Sửa chữ trong video (PATCH .../text): máy chủ nói "hook"/"caption", ta nói đúng từ thuật ngữ.
  empty_edit: "Chưa có chữ nào được sửa.",
  blank_hook: "Chữ mở đầu không được để trống.",
  hook_too_long: "Chữ mở đầu quá dài (tối đa 160 ký tự). Hãy rút ngắn lại.",
  hook_too_many_words: `Chữ mở đầu quá dài; tối đa ${HOOK_MAX_WORDS} từ. Hãy rút ngắn lại.`,
  blank_caption: "Chú thích không được để trống.",
  caption_too_long: "Chú thích quá dài (tối đa 300 ký tự). Hãy rút ngắn lại.",
  undeclared_dish_name:
    "Chữ có tên món chưa được xác nhận. Hãy bỏ tên món đó hoặc xác nhận món ở khung “Cần bạn xác nhận”.",
  text_safe_zone: "Chữ quá dài nên không vừa khung hình. Hãy rút ngắn lại.",
  text_timing: "Có chữ trong video bị đặt thời gian hiển thị không hợp lệ.",
  sources_not_ready: "Có clip không còn trong kho hoặc chưa xử lý xong. Mở lại “Tự chọn clip” và chọn lại.",
  format_pillar_mismatch: "Kiểu video này không hợp với chủ đề đã chọn. Chọn lại chủ đề hoặc để AI chọn.",
};

// snake_case identifiers (error codes, enum values) never belong in a staff message.
export const TECHNICAL_CODE = /\b[a-z]+(?:_[a-z]+)+\b/;

export interface FriendlyMessage {
  text: string;
  menuLink: boolean;
}

// Known server sentences that are not in plain words yet (older stored job errors) -> what staff read.
// Sentences the server already writes in Vietnamese are not listed: they pass through unchanged.
const SERVER_TEXT_PATTERNS: readonly (readonly [RegExp, string])[] = [
  [/enough eligible scenes/i, "Kho clip chưa đủ cảnh phù hợp để viết kịch bản. Nhập thêm clip hoặc chọn kiểu video khác."],
];

export function friendlyText(text: string | null | undefined, fallback: string): FriendlyMessage {
  const value = (text ?? "").trim();
  if (value.includes("Chưa có thực đơn đã duyệt")) return { text: MENU_MISSING_TEXT, menuLink: true };
  for (const [pattern, text] of SERVER_TEXT_PATTERNS) {
    if (pattern.test(value)) return { text, menuLink: false };
  }
  if (!value || findBannedWords(value).length > 0 || TECHNICAL_CODE.test(value)) {
    return { text: fallback, menuLink: false };
  }
  return { text: value, menuLink: false };
}

export function friendlyError(err: unknown, fallback: string): FriendlyMessage {
  const code = typeof err === "object" && err !== null ? (err as { code?: unknown }).code : undefined;
  // Own keys only: a code such as "constructor" must not match a property inherited from Object.
  if (typeof code === "string" && Object.hasOwn(ERROR_TEXT_BY_CODE, code)) {
    return { text: ERROR_TEXT_BY_CODE[code], menuLink: code === "brand_menu_missing" };
  }
  return friendlyText(err instanceof Error ? err.message : null, fallback);
}

export function friendlyJobError(job: Pick<JobOut, "last_error">, fallback: string): FriendlyMessage {
  return friendlyText(job.last_error, fallback);
}

/* ---- Báo sai and Cài đặt > Bài học đã ghi ---- */

export const FEEDBACK_KIND_ORDER: readonly FeedbackKind[] = ["wrong_dish", "bad_cut", "bad_idea", "other"];

export const FEEDBACK_KIND_LABELS: Record<FeedbackKind, string> = {
  wrong_dish: "Sai món",
  bad_cut: "Cắt ghép sai",
  bad_idea: "Ý tưởng không hợp",
  other: "Khác",
};

export const FEEDBACK_REASON_MAX = 1000;
export const UNKNOWN_DISH_LABEL = "Không rõ";
// Tiền tố dòng lỗi trong nhật ký tác vụ (thay cho mã "[ERROR]" kỹ thuật).
export const LOG_ERROR_LABEL = "Lỗi";
export const REPORT_MENU_FAILED_TEXT = "Chưa tải được menu món. Đóng hộp rồi mở lại.";
export const REPORT_NO_SCENES_TEXT = "Kịch bản này chưa có cảnh để chọn. Hãy chọn “Khác” hoặc “Ý tưởng không hợp”.";
export const REPORT_NO_JOB_TEXT = "Đã ghi bài học nhưng máy chưa nhận việc viết lại. Đóng hộp rồi bấm Báo sai lại nếu cần.";
export const REVISE_REPORT_HINT_TEXT = "Muốn chỉ rõ cảnh nào sai (sai món, cắt ghép xấu) thì bấm nút “Báo sai” ở trên để chọn từng cảnh.";
export const REPORT_BAD_IDEA_TEXT = "Muốn ý tưởng khác: tạo ý tưởng mới ở bước ①.";
export const REPORT_DEMOTE_TEXT = "Cảnh bạn chọn sẽ được dùng ít hơn ở các kịch bản sau.";
export const REPORT_NO_DISH_TEXT = (number: number) => `Máy chưa nhận ra món nào ở cảnh ${number}: chọn món đúng thì máy mới học được.`;
export const REPORT_REDO_RUNNING_TEXT = "Đang có bản làm lại chạy; cảnh vừa báo sẽ được tránh ở lần sau.";
export const LESSON_DEMOTED_TEXT = "cảnh bị hạ ưu tiên khi tìm";
/* ---- Bước ③: câu hỏi "AI chưa chắc ý tưởng này hợp" ---- */

export const IDEA_DOUBT_QUESTION = "AI chưa chắc ý tưởng này hợp với nhà hàng. Bạn có đồng ý dựng video này không?";
export const IDEA_REASON_PREFIX = "Lý do: ";
export const IDEA_REASON_MISSING = "AI không ghi lý do cụ thể.";
export const IDEA_EDIT_NOTE = "Sửa chữ không làm mất câu hỏi này vì AI hỏi về ý tưởng, không phải câu chữ.";
export const IDEA_REJECT_LABEL = "Không hợp, báo sai";

export const LESSONS_SETTINGS_HREF = "/settings#lessons";

/** One scene of a lesson in staff words ("không phải A → là B", "cảnh bị hạ ưu tiên khi tìm"). A demote
    comes from "Cắt ghép sai" or "Khác", so its words name neither. */
export function lessonSceneLine(scene: { wrong_dish?: string | null; right_dish?: string | null; effect: string }): string | null {
  if (scene.effect === "demote") return LESSON_DEMOTED_TEXT;
  if (scene.wrong_dish && scene.right_dish) return `không phải ${scene.wrong_dish} → là ${scene.right_dish}`;
  if (scene.wrong_dish) return `không phải ${scene.wrong_dish}`;
  if (scene.right_dish) return `là ${scene.right_dish}`;
  return null;
}

/* ---- Time ---- */

const pad2 = (n: number) => String(n).padStart(2, "0");

export function formatWait(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return minutes > 0 ? `${minutes} phút ${pad2(rest)} giây` : `${rest} giây`;
}

export function formatClock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  return `${pad2(Math.floor(total / 60))}:${pad2(total % 60)}`;
}

export function formatSeconds(ms: number): string {
  return `${(ms / 1000).toFixed(1).replace(".", ",")} giây`;
}

/* ---- Cài đặt > Thông tin nhà hàng (thẻ kết thúc) ---- */

export const RESTAURANT_MAP_MAX_BYTES = 5 * 1024 * 1024;
export const RESTAURANT_MAP_TYPES: readonly string[] = ["image/png", "image/jpeg"];
export const RESTAURANT_CARD_NOTE = "Thẻ kết thúc (2,5 giây cuối video) chỉ hiện đúng những gì bạn nhập ở đây.";
export const RESTAURANT_EMPTY_TEXT = "Chưa nhập thông tin: video sẽ không có thẻ kết thúc.";
export const RESTAURANT_BRANCHES_NOTE = (count: number) => `Thẻ chỉ hiện ${count} cơ sở đầu.`;
export const RESTAURANT_HOTLINE_TEXT = "Hotline chỉ gồm số, dấu cách và + . - ( ).";
export const RESTAURANT_INVITE_NOTE = "Không nhập lời mời: thẻ dùng câu kết của kịch bản.";
export const RESTAURANT_MAP_TYPE_TEXT = "Ảnh bản đồ phải là PNG hoặc JPG.";
export const RESTAURANT_MAP_TOO_BIG_TEXT = "Ảnh bản đồ lớn hơn 5 MB. Chọn ảnh nhỏ hơn.";
export const RESTAURANT_MAP_READY_TEXT = "Đã tải ảnh bản đồ. Bấm Lưu để dùng.";
export const RESTAURANT_SAVED_TEXT = "Đã lưu thông tin nhà hàng.";
/** Notes PUT /api/restaurant-info may return with a successful save (api/routes/restaurant.py). */
export const RESTAURANT_SAVE_NOTE: Record<string, string> = {
  end_card_map_dropped:
    "Đã lưu, nhưng thông tin dài nên thẻ kết thúc sẽ không có bản đồ. Viết ngắn lại nếu muốn hiện bản đồ.",
};

/* ---- Hiệu ứng (bước ③ dải cảnh). Giá trị trùng apps/api/src/vian_studio/planning/effects.py;
   tests/unit/planning/test_effect_labels_match_web.py giữ cho khớp. ---- */

export const TEXT_ANIMATION_LABELS: Record<string, string> = {
  pop: "Bật lên",
  fade: "Hiện dần",
  typewriter: "Gõ chữ",
  highlight: "Tô nổi",
  wave: "Nổi sóng",
  bounce: "Rơi nảy",
  slide_in: "Trượt vào",
  shake_text: "Rung chữ",
  color_shift: "Đổi màu",
  karaoke: "Sáng từng từ",
  slam: "Chữ dập",
  marker: "Khối màu quét",
  punch: "Mở đầu phóng mạnh",
};

export const MOTION_LABELS: Record<string, string> = {
  zoom_in: "Phóng chậm",
  zoom_out: "Lùi chậm",
  push_in: "Đẩy vào",
  spotlight: "Soi chi tiết",
  pan_left: "Lia trái",
  pan_right: "Lia phải",
  pan_up: "Lia lên",
  pan_down: "Lia xuống",
  swing: "Nghiêng nhẹ",
  shake: "Rung",
  freeze_push: "Đứng hình rồi phóng",
  speed_ramp: "Tua nhanh rồi hãm chậm",
  boomerang: "Lặp xuôi ngược",
  rack_focus: "Mờ sang nét",
  letterbox: "Mở rèm điện ảnh",
  shutter: "Chớp màn trập",
};

export const LOOK_LABELS: Record<string, string> = {
  warm: "Màu ấm",
  vivid: "Màu rực",
  bw_reveal: "Đen trắng → màu",
  fade_in_color: "Màu đậm dần",
  warm_bloom: "Toả sáng ấm",
};

export const LAYOUT_LABELS: Record<string, string> = {
  split2: "Hai ô",
  split3: "Ba ô",
  grid4: "Lưới bốn ô",
  side2: "Hai ô ngang",
  pip: "Hình trong hình",
  polaroid: "Thẻ ảnh nghiêng",
};

/* Sticker (planning/effects.py Sticker, rendering/stickers/*.png): hình emoji nhỏ bật lên ở góc cảnh. */
export const STICKER_LABELS: Record<string, string> = {
  yum: "Thèm ăn",
  drool: "Chảy nước miếng",
  fire: "Nóng hổi",
  heart: "Tim",
  sparkle: "Lấp lánh",
  wow: "Ngạc nhiên",
  ok: "Chuẩn",
  star_eyes: "Mê tít",
};
/** Chip on a clip that carries a sticker: "Sticker: <nhãn>". */
export const STICKER_CHIP = "Sticker";

/* Phần của video (beat) theo BeatRole của planning/schemas.py: mỗi vai trò một nhãn ngắn. */
export const BEAT_ROLE_LABELS: Record<string, string> = {
  hook: "Mở đầu",
  preparation: "Chuẩn bị",
  food: "Món ăn",
  experience: "Trải nghiệm",
  interaction: "Hỏi người xem",
  cultural_hook: "Chuyện văn hoá",
  table: "Bày mâm",
  resolution: "Chốt lại",
  item: "Món trong danh sách",
  detail: "Cận cảnh",
  process: "Đang làm",
  arrival: "Tới quán",
  ambience: "Không khí",
  reaction: "Phản ứng",
  cta: "Kêu gọi",
};

/* ---- Chữ kỹ thuật lọt vào tóm tắt ý tưởng và thẻ clip (D1) ---- */

// Time range after a beat name: "(0–2s)" -> "(0–2 giây)".
const BEAT_TIME = String.raw`\s*\(\s*\d+\s*[–-]\s*\d+\s*s\s*\)`;
const BEAT_ROLE_BEFORE_TIME = new RegExp(
  String.raw`\b(${Object.keys(BEAT_ROLE_LABELS)
    .sort((a, b) => b.length - a.length)
    .join("|")})(?=${BEAT_TIME})`,
  "gi"
);
const BEAT_TIME_RANGE = /\(\s*(\d+)\s*[–-]\s*(\d+)\s*s\s*\)/g;
const CODE_ASSIGNMENT = /\s*\(\s*[a-z]+(?:_[a-z]+)*\s*=\s*[\w.]+\s*\)/gi;
const LOOSE_CODE = /\b[a-z]+(?:_[a-z]+)+\b/gi;

/** AI-written idea text in staff words: "(keep_source_audio=false)" is dropped, beat names such as
    "Hook (0–2s)" / "Cultural_hook (0–3s)" take their BEAT_ROLE_LABELS word, any other snake_case token loses its underscores. */
export function humanizeIdeaText(text: string): string {
  if (!text) return text;
  return text
    .replace(CODE_ASSIGNMENT, "")
    .replace(BEAT_ROLE_BEFORE_TIME, (word) => BEAT_ROLE_LABELS[word.toLowerCase()] ?? word)
    .replace(BEAT_TIME_RANGE, "($1–$2 giây)")
    .replace(/\bItem\s+(\d+)\b/g, "Món $1")
    .replace(LOOSE_CODE, (word) => BEAT_ROLE_LABELS[word.toLowerCase()] ?? word.replace(/_/g, " "));
}

/* Nền tảng của clip (SourcePlatform của máy chủ: tiktok, manual; ô lọc ở Kho clip còn kể thêm vài nền tảng). */
export const PLATFORM_LABELS: Record<string, string> = {
  tiktok: "TikTok",
  youtube: "YouTube",
  instagram: "Instagram",
  manual: "Tải lên thủ công",
  local: "Tải lên cục bộ",
};
export const OTHER_PLATFORM_LABEL = "Nguồn khác";

export function platformLabel(platform: string | null | undefined): string {
  return effectLabel(PLATFORM_LABELS, (platform ?? "").toLowerCase()) ?? OTHER_PLATFORM_LABEL;
}

/* Chất lượng nguồn (SourceQuality của máy chủ): file gốc hay bản tải từ mạng. */
export const SOURCE_QUALITY_LABELS: Record<string, string> = {
  original: "Bản gốc",
  platform_ok: "Bản tải từ mạng, đủ nét",
  platform_low: "Bản tải từ mạng, kém nét",
  unknown: "Chưa rõ",
};

export function sourceQualityLabel(quality: string | null | undefined): string {
  return effectLabel(SOURCE_QUALITY_LABELS, quality) ?? SOURCE_QUALITY_LABELS.unknown;
}

export const END_CARD_LABEL = "Thẻ kết thúc";
/* Độ dài thẻ kết thúc: API không công bố ("Thiếu ở API"); chép từ effects.END_CARD_MS, có test Python giữ khớp. */
export const END_CARD_MS = 2500;
export const END_CARD_NOTE = "Tên, địa chỉ lấy từ Cài đặt > Thông tin nhà hàng.";

/** Chip on a clip that carries hot vapour (steam, planning/effects.py; a boolean, not an enum value: kept out of the GLOSSARY, a Python test pins this word). */
export const STEAM_LABEL = "Khói nóng";

/** Chip on a clip that carries the glass tag with the dish name (a boolean in planning/effects.py: the Python test pins this word). */
export const GLASS_TAG_LABEL = "Nhãn tên món";

/** Chip on the clip whose dish is ticked in the video's dish checklist (code only, `tick` 1-9: not an enum value; the Python test pins this word). */
export const CHECKLIST_LABEL = "Tích món";

/** Chip on a clip that carries a Top 3 numeral (code only, not an enum value, so not in the planning GLOSSARY). */
export const NUMERAL_LABEL = "Số lớn";

/** Staff word of an effect value; null for "none"/"single" and unknown values (never the raw key). */
export function effectLabel(labels: Record<string, string>, value: unknown): string | null {
  return typeof value === "string" && Object.hasOwn(labels, value) ? labels[value] : null;
}

/* Tên 25 chuyển cảnh (nguồn: dieu-phoi/giai-doan-b/nhan-B.md mục C). Mã là chuỗi mở: mã lạ rơi về nhãn chung. */
export const TRANSITION_LABELS: Record<string, string> = {
  cut: "Cắt thẳng",
  match_cut: "Cắt nối nhịp",
  dissolve: "Mờ chồng",
  fade_black: "Tối dần rồi sáng",
  blur: "Nhoè rồi rõ",
  slide: "Trượt ngang",
  zoom: "Phóng chuyển cảnh",
  slide_right: "Trượt sang phải",
  slide_up: "Trượt lên trên",
  slide_down: "Trượt xuống dưới",
  wipe_left: "Quét sang trái",
  wipe_right: "Quét sang phải",
  circle_open: "Mở vòng tròn",
  circle_close: "Đóng vòng tròn",
  fade_white: "Loé trắng chuyển",
  radial: "Quét xoay tròn",
  pixelize: "Vỡ hạt chuyển",
  whip: "Vụt ngang nhoè",
  zoom_through: "Phóng xuyên cảnh",
  flash_hit: "Loé sáng ấm",
  spin: "Xoay tròn cảnh",
  cube_flip: "Lật khối",
  light_leak: "Vệt nắng quét",
  lens_warp: "Phồng rồi bung",
  split_curtain: "Tách rèm đôi",
};
export const OTHER_TRANSITION_LABEL = "Chuyển cảnh khác";
export const transitionLabel = (code: string): string => TRANSITION_LABELS[code] ?? OTHER_TRANSITION_LABEL;

/* Mô tả ngắn từng chuyển cảnh (nguồn: nhan-B.md mục C, tối đa 12 từ). Test Python `test_transition_labels_match_web.py` giữ khớp. */
export const TRANSITION_DESCRIPTIONS: Record<string, string> = {
  cut: "Chuyển sang cảnh sau ngay, không có hiệu ứng.",
  match_cut: "Nối liền hai cảnh có dáng hoặc động tác giống nhau.",
  dissolve: "Cảnh trước mờ dần hoà vào cảnh sau.",
  fade_black: "Hình tối xuống nền đen rồi mở sang cảnh mới.",
  blur: "Cảnh mờ nhoè nhẹ rồi rõ dần sang cảnh sau.",
  slide: "Cảnh mới trượt ngang qua để thay cảnh cũ.",
  zoom: "Phóng to nhanh vào khung hình để sang cảnh mới.",
  slide_right: "Cảnh mới trượt sang phải để thế chỗ cảnh cũ.",
  slide_up: "Cảnh mới đẩy từ dưới lên thay cảnh cũ.",
  slide_down: "Cảnh mới trượt từ trên xuống thay cảnh cũ.",
  wipe_left: "Đường quét chạy sang trái, lộ dần cảnh mới.",
  wipe_right: "Đường quét chạy sang phải, lộ dần cảnh mới.",
  circle_open: "Vòng tròn mở rộng từ giữa, lộ ra cảnh mới.",
  circle_close: "Vòng tròn thu nhỏ vào giữa rồi sang cảnh mới.",
  fade_white: "Màn hình sáng trắng nhẹ rồi hiện cảnh mới.",
  radial: "Cảnh mới quét theo vòng tròn như kim đồng hồ.",
  pixelize: "Hình vỡ thành các ô vuông nhỏ rồi ghép cảnh mới.",
  whip: "Cảnh vụt ngang, nhoè nhanh sang cảnh kế.",
  zoom_through: "Hình phóng sâu rồi mở ra cảnh kế.",
  flash_hit: "Ánh ấm loé lên đúng lúc đổi cảnh.",
  spin: "Khung hình xoay tròn để lộ cảnh tiếp theo.",
  cube_flip: "Cảnh trước lật như mặt khối sang cảnh sau.",
  light_leak: "Một vệt sáng ấm quét ngang toàn khung hình.",
  lens_warp: "Hình phồng cong ở giữa rồi bung sang cảnh mới.",
  split_curtain: "Cảnh trước tách đôi sang hai bên, lộ cảnh sau.",
};
export const transitionDescription = (code: string): string => TRANSITION_DESCRIPTIONS[code] ?? "";
