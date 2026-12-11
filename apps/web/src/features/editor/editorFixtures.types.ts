/**
 * Kiểu TẠM cho bộ giả API của màn biên tập (giai đoạn B, task B0.6).
 *
 * `TimelineDetail.data` trong `generated.ts` là từ điển không kiểu, và các đường dẫn mới của giai đoạn B
 * (bảng phân cảnh, kiểm kho cảnh, duyệt từng cảnh, sự kiện góp ý) chưa có trong `openapi.json`.
 * Các kiểu dưới đây khai báo tay theo PLAN mục 2 (2.1, 2.2, 2.3, 2.5) và `planning/schemas.py`.
 *
 * U13: API thật đã gộp và `generated.ts` có đủ đường dẫn. `TimelineDetail.data` vẫn là từ điển không kiểu nên các kiểu dữ liệu kịch bản ở
 * đây còn dùng (màn biên tập đọc phòng thủ); các kiểu có bản trong `generated.ts` (Placement, sự kiện góp ý, gói góp ý gom) được
 * `editorFixtures.types.compat.test.ts` ép khớp ở `tsc --noEmit`. Tên trường giữ dạng snake_case của JSON.
 */
import type { LineageClip, TimelineDetail } from "@/lib/api";

/* ---------- Giá trị rời (chép từ planning/effects.py, planning/formats.py) ---------- */

export type TextStyleRole = "hook_primary" | "body" | "cta";
export type TextPosition = "top" | "middle" | "bottom";
export type TextAnimation =
  | "none" | "pop" | "fade" | "typewriter" | "highlight" | "wave" | "bounce" | "slide_in"
  | "shake_text" | "color_shift" | "karaoke" | "slam" | "marker" | "punch";
export type Motion =
  | "none" | "zoom_in" | "zoom_out" | "push_in" | "spotlight" | "pan_left" | "pan_right" | "pan_up"
  | "pan_down" | "swing" | "shake" | "freeze_push" | "speed_ramp" | "boomerang" | "rack_focus"
  | "letterbox" | "shutter";
export type ClipLook = "none" | "warm" | "vivid" | "bw_reveal" | "fade_in_color" | "warm_bloom";
export type Layout = "single" | "split2" | "split3" | "grid4" | "side2" | "pip" | "polaroid";
export type Sticker = "none" | "yum" | "drool" | "fire" | "heart" | "sparkle" | "wow" | "ok" | "star_eyes";
export type Transition =
  | "cut" | "match_cut" | "dissolve" | "fade_black" | "slide" | "zoom" | "slide_right" | "slide_up"
  | "slide_down" | "wipe_left" | "wipe_right" | "circle_open" | "circle_close" | "fade_white" | "blur"
  | "radial" | "pixelize" | "whip" | "zoom_through" | "flash_hit" | "spin" | "cube_flip" | "light_leak"
  | "lens_warp" | "split_curtain";
export type BeatRole =
  | "hook" | "preparation" | "food" | "experience" | "interaction" | "cultural_hook" | "table"
  | "resolution" | "item" | "detail" | "process" | "arrival" | "ambience" | "reaction" | "cta";

/** Kiểu chữ mới (PLAN 2.3: `look`), màu nhấn, bộ font: danh sách thật do T11 quyết nên ở đây chỉ là chuỗi. */
export type TextLookId = string;
export type AccentId = string;
export type FontPackId = string;

/** Một lựa chọn trong danh sách do dữ liệu cấp (kiểu chữ, màu nhấn, kiểu hiện): mã, nhãn tiếng Việt, màu (nếu có). */
export type TextOption = { id: string; label: string; color?: string };

/** Ba danh sách của panel chữ. Giao diện KHÔNG tự ghi cứng: danh sách đi vào qua đây (thật: `text/textOptions.ts`, mã đúng của máy chủ). */
export type TextOptions = { looks: TextOption[]; accents: TextOption[]; reveals: TextOption[] };

/* ---------- Hình học overlay (PLAN 2.3) ---------- */

/** Tâm theo tỉ lệ khung 0..1, cỡ 0,5..2,0, xoay -30..30 độ. */
export interface Placement {
  x: number;
  y: number;
  scale: number;
  rotation: number;
}

export const PLACEMENT_LIMITS = {
  x: [0, 1],
  y: [0, 1],
  scale: [0.5, 2.0],
  rotation: [-30, 30],
} as const;

/** Hiệu ứng trên một cảnh có thể mang vị trí riêng (VideoClip.placements). */
export type EffectSlot = "sticker" | "glass_tag" | "steam" | "numeral";

/* ---------- Dữ liệu kịch bản: `TimelineDetail.data` (planning/schemas.py Timeline) ----------
 * Dùng `type` (không phải `interface`) để gán được cho `{ [key: string]: unknown }` của generated.ts.
 * Trường mang giá trị mặc định bị nén khỏi JSON, nên ở đây chúng là tuỳ chọn: bản cũ không có khoá mới. */

export type EditorTextOverlay = {
  text: string;
  start_ms: number;
  end_ms: number;
  style: TextStyleRole;
  position?: TextPosition | null;
  animation?: TextAnimation;
  highlight_text?: string | null;
  /** Mới ở giai đoạn B. */
  placement?: Placement | null;
  look?: TextLookId | null;
  accent?: AccentId | null;
};

export type EditorVideoClip = {
  scene_id: string;
  source_in_ms: number;
  source_out_ms: number;
  timeline_in_ms: number;
  crop_mode: "smart_9_16" | "center_9_16";
  transition_out: Transition;
  motion?: Motion;
  look?: ClipLook;
  focus?: { x: number; y: number } | null;
  layout?: Layout;
  panels?: { scene_id: string; source_in_ms: number; source_out_ms: number; label?: string | null }[];
  label?: string | null;
  numeral?: number | null;
  sticker?: Sticker;
  steam?: boolean;
  glass_tag?: boolean;
  tick?: number | null;
  /** Mới ở giai đoạn B. */
  placements?: Partial<Record<EffectSlot, Placement>> | null;
};

export type EditorTimelineData = {
  schema_version: "1.0";
  concept_id: string;
  title: string;
  pillar: "food_craving" | "brand_story";
  target_duration_ms: number;
  hook: string;
  tracks: {
    video: EditorVideoClip[];
    text: EditorTextOverlay[];
    audio: {
      music_asset_id: string | null;
      keep_source_audio: boolean;
      ducking: boolean;
      voiceover: { enabled: boolean; script: string | null; voice_profile_id: string | null; start_ms: number | null; max_duration_ms: number };
    };
  };
  caption: string;
  hashtags: string[];
  claims: never[];
  editor_notes: string[];
  end_card?: boolean | null;
  /** Mới ở giai đoạn B. */
  font_pack?: FontPackId | null;
  checklist_at?: Placement | null;
};

/** `TimelineDetail` với `data` đã có kiểu. Vẫn gán được cho `TimelineDetail` của generated.ts. */
export type EditorTimelineDetail = Omit<TimelineDetail, "data" | "validation_report"> & {
  data: EditorTimelineData;
  validation_report: { beats: { role: BeatRole; scene_ids: string[]; description: string }[]; [key: string]: unknown };
};

export type EditorLineageClip = LineageClip;

/** Cờ "clip gốc có sẵn chữ" của một cảnh (PLAN E3). Đã có thật ở `LineageScene.has_source_text` (generated.ts); kiểu này chỉ còn cho bộ giả cũ. */
export type SourceTextFlag = { has_source_text?: boolean };

/* ---------- Bảng phân cảnh (PLAN 2.1, S1, S4) ---------- */

export type ShotSource = "library" | "pending";

export type Shot = {
  role: BeatRole;
  /** Cảnh trong kho; null khi `source` là "pending" (chưa có cảnh phù hợp). */
  scene_id: string | null;
  keyframe_n: number | null;
  content: string;
  on_screen_text: string | null;
  look: TextLookId | null;
  effect: string | null;
  transition: Transition | null;
  duration_ms: number;
  source: ShotSource;
  /** Lời mô tả cảnh cần tìm trong kho (≤120 ký tự). */
  shot_query?: string | null;
  /** Tên món đã xác minh mà cảnh đòi; null khi không đòi món. */
  needs_dish?: string | null;
};

/** Một cảnh trong `GET /concepts/{id}/storyboard`: kèm ảnh. */
export type StoryboardShotOut = Shot & { keyframe_url: string | null };

export type CoverageAction = "upload" | "animated" | "flow" | "edit_idea";

export type CoverageCovered = { shot_index: number; scene_id: string; score: number };

export type CoverageMissing = {
  shot_index: number;
  /** Mô tả cảnh nguyên văn. */
  description: string;
  shot_query: string;
  best_score: number;
  reason: string;
};

export type CoverageSuggestion = { action: CoverageAction; label: string };

export type Coverage = {
  covered: CoverageCovered[];
  missing: CoverageMissing[];
  suggestions: CoverageSuggestion[];
};

export type ShotVerdict = "hop" | "doi" | "bo";

export type ShotReview = {
  shot_index: number;
  verdict: ShotVerdict;
  reason_codes: string[];
  note: string | null;
};

/** `GET /concepts/{id}/storyboard`. `status` "shortlisted" = bảng đang chờ duyệt (PLAN 2.1). */
export type StoryboardOut = {
  concept_id: string;
  status: "shortlisted" | "scripting" | "validated";
  title: string;
  summary: string;
  cover_url: string | null;
  shot_count: number;
  duration_ms: number;
  shots: StoryboardShotOut[];
  coverage: Coverage;
  review: ShotReview[];
  approved: boolean;
};

/* ---------- Duyệt từng cảnh và gửi gom (PLAN 2.5, E2a) ---------- */

export type SceneReview = {
  clip_index: number;
  /** null: cảnh chưa xem nhưng có ghi chú (không phải "hợp"). */
  verdict: ShotVerdict | null;
  reason_codes: string[];
  note: string | null;
};

export type TimedMark = { at_ms: number; clip_index: number; text: string };

/** `index`: vị trí của chữ trong dải chữ (đúng tên trường `TextEditIn.index` của máy chủ). */
export type TextEdit = { index: number; text: string };

/** `POST /timelines/{id}/revise-batch`. */
export type ReviseBatchIn = {
  scene_reviews: SceneReview[];
  text_edits: TextEdit[];
  marks: TimedMark[];
  whole_note: string | null;
};

/* ---------- Sự kiện góp ý (PLAN 2.5, bảng feedback_events) ---------- */

export type FeedbackEventSource = "storyboard" | "editor" | "review" | "bao_sai" | "create" | "library";

export type FeedbackEventKind =
  | "scene_verdict" | "shot_verdict" | "text_edit" | "overlay_move" | "overlay_style"
  | "transition_change" | "effect_change" | "scene_insert" | "scene_remove" | "scene_reorder"
  | "timed_note" | "whole_note" | "storyboard_note" | "coverage_choice" | "ai_suggestion" | "report_wrong"
  // Thêm sau khi API thật gộp (generated.ts `feedback_get_feedback_events`, feedback_events/schemas.py `FeedbackKind`).
  | "scene_note" | "storyboard_review" | "undo" | "render_review" | "claim_edit" | "scene_exclude"
  // Ghi cho bài học giai đoạn C (K4): nhãn món, duyệt ý tưởng, cảnh hoạt hoạ, xoá video, tắt bài học.
  | "dish_label" | "concept_review" | "animated_scene" | "timeline_delete" | "lesson_retire";

export type FeedbackEventStatus =
  | "applied"
  | "pending"
  | "sent"
  | "resolved"
  | "discarded"
  | "failed";

export type FeedbackEvent = {
  id: string;
  created_at: string;
  updated_at: string;
  project_id: string;
  source: FeedbackEventSource;
  kind: FeedbackEventKind;
  concept_id: string | null;
  timeline_id: string | null;
  render_id: string | null;
  clip_index: number | null;
  shot_index: number | null;
  at_ms: number | null;
  scene_ref: string | null;
  target_ref: string | null;
  verdict: ShotVerdict | null;
  reason_codes: string[];
  /** Tối đa 1000 ký tự. */
  reason_text: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  actor_id: string;
  actor_name: string;
  batch_id: string | null;
  status: FeedbackEventStatus;
  result_timeline_id: string | null;
  lesson_id: string | null;
};
