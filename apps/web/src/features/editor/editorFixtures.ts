/**
 * Bộ giả API có kiểu cho màn biên tập (giai đoạn B, task B0.6): để các việc giao diện U* chạy và thử được
 * khi API thật chưa gộp. Mọi dữ liệu ở đây là GIẢ, chỉ dùng cho thử nghiệm và màn xem trước.
 *
 * Mỗi `make*` trả bản MỚI mỗi lần gọi (sửa bản này không đụng bản kia); các hằng `editorTimeline`,
 * `storyboardCovered`... là một bản dựng sẵn, chỉ để đọc.
 *
 * Không có tên món: cảnh đòi món để null ("Thiếu ở nguồn"), không bịa thực đơn.
 *
 * U13: màn biên tập đã dùng API thật; bộ giả này chỉ còn cho test và ảnh chụp (xem editorFixtures.types.ts).
 */
import type { TimelineDetail } from "@/lib/api";
import { TEXT_ANIMATION_LABELS } from "@/lib/labels";

type Lineage = TimelineDetail["lineage"];
import type {
  BeatRole,
  Coverage,
  EditorTextOverlay,
  EditorTimelineDetail,
  EditorVideoClip,
  FeedbackEvent,
  Placement,
  ReviseBatchIn,
  SceneReview,
  Shot,
  StoryboardOut,
  StoryboardShotOut,
  TextOption,
  TextOptions,
} from "./editorFixtures.types";
import { revealOptionsFromLabels } from "./text/textModel";
import { textOptions } from "./text/textOptions";

/* ---------- Mã giả cố định ---------- */

const uuid = (n: number): string => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

export const FIXTURE_IDS = {
  concept: uuid(1),
  script: uuid(2),
  timeline: uuid(3),
  render: uuid(4),
  /** Mã cảnh trong kho giả: cảnh i ở vị trí i. */
  scenes: [uuid(101), uuid(102), uuid(103), uuid(104), uuid(105), uuid(106)],
} as const;

export const FIXTURE_PROJECT_ID = "vi-an";
const FIXTURE_TIME = "2026-12-10T09:00:00Z";

/** Giống `media_url("keyframe", scene_id, n)` của API (apps/api/.../api/media.py). */
export const keyframeUrl = (sceneId: string, n: number): string => `/api/media/keyframe-${sceneId}-${n}`;

/* ---------- Phần nhỏ ---------- */

export function makePlacement(overrides: Partial<Placement> = {}): Placement {
  return { x: 0.5, y: 0.5, scale: 1, rotation: 0, ...overrides };
}

export function makeOverlay(overrides: Partial<EditorTextOverlay> = {}): EditorTextOverlay {
  return { text: "Chữ thử", start_ms: 0, end_ms: 2500, style: "body", ...overrides };
}

/* ---------- Kịch bản ---------- */

interface ClipSpec {
  role: BeatRole;
  sceneIndex: number;
  durationMs: number;
  transition: EditorVideoClip["transition_out"];
}

const CLIP_SPECS: ClipSpec[] = [
  { role: "hook", sceneIndex: 0, durationMs: 3000, transition: "dissolve" },
  { role: "food", sceneIndex: 1, durationMs: 3500, transition: "zoom" },
  { role: "food", sceneIndex: 2, durationMs: 3000, transition: "whip" },
  { role: "cta", sceneIndex: 3, durationMs: 2500, transition: "cut" },
];

/** Kịch bản KIỂU CŨ: không có khoá nào của giai đoạn B (placement, look, accent, font_pack...). */
function legacyDetail(): EditorTimelineDetail {
  let cursor = 0;
  const clips: EditorVideoClip[] = CLIP_SPECS.map((spec) => {
    const clip: EditorVideoClip = {
      scene_id: FIXTURE_IDS.scenes[spec.sceneIndex],
      source_in_ms: 1000,
      source_out_ms: 1000 + spec.durationMs,
      timeline_in_ms: cursor,
      crop_mode: "smart_9_16",
      transition_out: spec.transition,
    };
    cursor += spec.durationMs;
    return clip;
  });
  clips[1] = { ...clips[1], motion: "push_in", sticker: "yum" };
  clips[2] = { ...clips[2], steam: true };
  const total = cursor;

  const lineage: Lineage = {
    timeline_id: FIXTURE_IDS.timeline,
    title: "Video thử cho màn biên tập",
    hook: "Món ngon chờ bạn",
    clips: clips.map((clip, index) => ({
      index,
      scene_id: clip.scene_id,
      source_in_ms: clip.source_in_ms,
      source_out_ms: clip.source_out_ms,
      timeline_in_ms: clip.timeline_in_ms,
      duration_ms: clip.source_out_ms - clip.source_in_ms,
      crop_mode: clip.crop_mode,
      layout: "single",
      panels: [],
      scene: {
        id: clip.scene_id,
        start_ms: 0,
        end_ms: 6000,
        keyframe_urls: [1, 2, 3].map((n) => keyframeUrl(clip.scene_id, n)),
        transcript: null,
        dishes: [],
        owner_confirmed: false,
        has_source_text: false,
      },
      source: null,
    })),
  };

  return {
    id: FIXTURE_IDS.timeline,
    concept_id: FIXTURE_IDS.concept,
    script_id: FIXTURE_IDS.script,
    created_at: FIXTURE_TIME,
    title: "Video thử cho màn biên tập",
    hook: "Món ngon chờ bạn",
    caption: "Ghé quán thử nhé",
    hashtags: ["#viantest"],
    format: "story",
    pillar: "food_craving",
    duration_ms: total,
    featured: false,
    needs_claim_review: false,
    render_id: null,
    render_status: null,
    validation_status: "valid",
    lineage,
    validation_report: {
      beats: CLIP_SPECS.map((spec, index) => ({
        role: spec.role,
        scene_ids: [clips[index].scene_id],
        description: "Cảnh thử",
      })),
    },
    data: {
      schema_version: "1.0",
      concept_id: FIXTURE_IDS.concept,
      title: "Video thử cho màn biên tập",
      pillar: "food_craving",
      target_duration_ms: total,
      hook: "Món ngon chờ bạn",
      tracks: {
        video: clips,
        text: [
          { text: "Món ngon chờ bạn", start_ms: 0, end_ms: 2500, style: "hook_primary", position: "top", animation: "pop" },
          { text: "Nóng hổi từng thìa", start_ms: 3200, end_ms: 6000, style: "body", position: "bottom" },
          { text: "Ghé quán nhé", start_ms: 9500, end_ms: total, style: "cta", position: "bottom" },
        ],
        audio: {
          music_asset_id: null,
          keep_source_audio: true,
          ducking: false,
          voiceover: { enabled: false, script: null, voice_profile_id: null, start_ms: null, max_duration_ms: 8000 },
        },
      },
      caption: "Ghé quán thử nhé",
      hashtags: ["#viantest"],
      claims: [],
      editor_notes: [],
    },
  };
}

export function makeLegacyEditorTimeline(overrides: Partial<EditorTimelineDetail> = {}): EditorTimelineDetail {
  return { ...legacyDetail(), ...overrides };
}

/**
 * Kịch bản KIỂU MỚI: chữ có `placement`/`look`/`accent` (PLAN 2.3), cảnh có `placements`,
 * video có `font_pack` và `checklist_at`; vẫn còn một dòng chữ cũ không có khoá mới.
 */
export function makeEditorTimeline(overrides: Partial<EditorTimelineDetail> = {}): EditorTimelineDetail {
  const detail = legacyDetail();
  const { data } = detail;
  const [hook, body, cta] = data.tracks.text;
  data.tracks.text = [
    { ...hook, placement: makePlacement({ x: 0.5, y: 0.2, scale: 1.2, rotation: -6 }), look: "13", accent: "vi_an_brown" },
    body, // chữ cũ: không placement, không look
    { ...cta, placement: makePlacement({ x: 0.5, y: 0.82, scale: 1, rotation: 0 }), look: "20", accent: "beige" },
  ];
  data.tracks.video[1] = {
    ...data.tracks.video[1],
    placements: { sticker: makePlacement({ x: 0.8, y: 0.2, scale: 1, rotation: 8 }) },
  };
  data.tracks.video[2] = {
    ...data.tracks.video[2],
    placements: { steam: makePlacement({ x: 0.45, y: 0.55, scale: 1.4, rotation: 0 }) },
  };
  data.font_pack = "p1";
  data.checklist_at = makePlacement({ x: 0.2, y: 0.75, scale: 1, rotation: 0 });
  return { ...detail, ...overrides };
}

/**
 * Luật chuyển cảnh mạnh do SERVER giữ (planning/effects.py: SOFT_TRANSITIONS, MAX_STRONG_TRANSITIONS).
 * Giao diện không tự quyết: chỉ đọc luật này. Đây là bản giả để thử.
 *
 * U13: màn thật lấy luật từ `GET /formats/{id}/transitions` (`rulesFromFormat`); hằng này chỉ còn cho test.
 */
export const transitionRulesFixture = {
  softTransitions: ["cut", "match_cut", "dissolve", "fade_black", "blur"],
  maxStrong: 2,
} as const;

/**
 * Đánh dấu cảnh có chữ sẵn trong clip gốc (PLAN E3: `LineageScene.has_source_text`, từ `Scene.ocr`).
 * Trả bản mới, không sửa bản vào. Dùng cho thẻ "AI lưu ý".
 *
 * U13: trường thật nằm ở API (`/timelines/{id}` → lineage.clips[].scene.has_source_text); hàm này chỉ dựng bộ giả cho test.
 */
export function withSourceText(detail: EditorTimelineDetail, clipIndexes: readonly number[]): EditorTimelineDetail {
  const clips = detail.lineage.clips.map((clip) =>
    clipIndexes.includes(clip.index) && clip.scene ? { ...clip, scene: { ...clip.scene, has_source_text: true } as typeof clip.scene } : clip
  );
  return { ...detail, lineage: { ...detail.lineage, clips } };
}

/** Kịch bản mới có một cảnh (cảnh 2) mà clip gốc đã có chữ sẵn. */
export const SOURCE_TEXT_CLIP_INDEX = 1;
export const makeEditorTimelineWithSourceText = (): EditorTimelineDetail =>
  withSourceText(makeEditorTimeline(), [SOURCE_TEXT_CLIP_INDEX]);

export const editorTimeline: EditorTimelineDetail = makeEditorTimeline();
export const legacyEditorTimeline: EditorTimelineDetail = makeLegacyEditorTimeline();

/** Để chỗ dùng chỉ cần `TimelineDetail` của generated.ts. */
export const asTimelineDetail = (detail: EditorTimelineDetail): TimelineDetail => detail;

/* ---------- Bảng phân cảnh và kiểm kho cảnh ---------- */

const libraryShot = (role: BeatRole, sceneIndex: number, content: string, durationMs: number, extra: Partial<Shot> = {}): Shot => ({
  role,
  scene_id: FIXTURE_IDS.scenes[sceneIndex],
  keyframe_n: 1,
  content,
  on_screen_text: null,
  look: null,
  effect: null,
  transition: "dissolve",
  duration_ms: durationMs,
  source: "library",
  shot_query: null,
  needs_dish: null,
  ...extra,
});

const pendingShot = (role: BeatRole, content: string, durationMs: number, extra: Partial<Shot> = {}): Shot => ({
  role,
  scene_id: null,
  keyframe_n: null,
  content,
  on_screen_text: null,
  look: null,
  effect: null,
  transition: "dissolve",
  duration_ms: durationMs,
  source: "pending",
  shot_query: content.slice(0, 120),
  needs_dish: null,
  ...extra,
});

const withPicture = (shot: Shot): StoryboardShotOut => ({
  ...shot,
  keyframe_url: shot.scene_id && shot.keyframe_n != null ? keyframeUrl(shot.scene_id, shot.keyframe_n) : null,
});

const coveredShots = (): Shot[] => [
  libraryShot("hook", 0, "Cận cảnh hơi nóng bốc lên từ bát", 2500, { on_screen_text: "Món ngon chờ bạn", look: "13" }),
  libraryShot("food", 1, "Thìa đầu tiên được múc lên", 3500, { effect: "push_in" }),
  libraryShot("food", 2, "Khách ăn và cười", 3500),
  libraryShot("experience", 3, "Không gian quán buổi tối", 3000, { transition: "cut" }),
  libraryShot("cta", 4, "Cảnh cuối mời khách ghé quán", 2500, { on_screen_text: "Ghé quán nhé", transition: "cut" }),
];

const coverageOf = (shots: Shot[]): Coverage => {
  const covered = shots.flatMap((shot, shot_index) =>
    shot.source === "library" && shot.scene_id ? [{ shot_index, scene_id: shot.scene_id, score: 0.82 }] : []
  );
  const missing = shots.flatMap((shot, shot_index) =>
    shot.source === "pending"
      ? [
          {
            shot_index,
            description: shot.content,
            shot_query: shot.shot_query ?? shot.content.slice(0, 120),
            best_score: shot_index % 2 === 0 ? 0.31 : 0.18,
            reason: "Chưa có cảnh nào đủ gần với mô tả này",
          },
        ]
      : []
  );
  return {
    covered,
    missing,
    suggestions:
      missing.length === 0
        ? []
        : [
            { action: "upload", label: "Tải thêm clip" },
            { action: "animated", label: "Làm cảnh hoạt hoạ" },
            { action: "flow", label: "Tạo cảnh bằng AI" },
            { action: "edit_idea", label: "Sửa lại ý tưởng" },
          ],
  };
};

export function makeCoverage(overrides: Partial<Coverage> = {}): Coverage {
  return { ...coverageOf(coveredShots()), ...overrides };
}

function storyboardFrom(shots: Shot[], overrides: Partial<StoryboardOut>): StoryboardOut {
  const outs = shots.map(withPicture);
  return {
    concept_id: FIXTURE_IDS.concept,
    status: "shortlisted",
    title: "Bảng phân cảnh thử",
    summary: "Video ngắn giới thiệu quán, mở bằng cảnh hơi nóng.",
    cover_url: outs[0]?.keyframe_url ?? null,
    shot_count: outs.length,
    duration_ms: outs.reduce((sum, shot) => sum + shot.duration_ms, 0),
    shots: outs,
    coverage: coverageOf(shots),
    review: [],
    approved: false,
    ...overrides,
  };
}

/** Bảng đủ cảnh: không có chỗ thiếu. */
export function makeStoryboard(overrides: Partial<StoryboardOut> = {}): StoryboardOut {
  return storyboardFrom(coveredShots(), overrides);
}

/** Bảng thiếu cảnh: hai cảnh chưa có trong kho (nguồn "pending", không ảnh), kèm 4 đề nghị. */
export function makeStoryboardMissing(overrides: Partial<StoryboardOut> = {}): StoryboardOut {
  const shots = coveredShots();
  shots[2] = pendingShot("food", "Khách ăn và cười", 3500);
  shots[3] = pendingShot("experience", "Toàn cảnh quán lúc đông khách", 3000, { transition: "cut" });
  return storyboardFrom(shots, overrides);
}

export const storyboardCovered: StoryboardOut = makeStoryboard();
export const storyboardMissing: StoryboardOut = makeStoryboardMissing();

/* ---------- Duyệt từng cảnh và gửi gom ---------- */

export function makeSceneReview(overrides: Partial<SceneReview> = {}): SceneReview {
  return { clip_index: 0, verdict: "hop", reason_codes: [], note: null, ...overrides };
}

export const sceneReviewsSample: SceneReview[] = [
  makeSceneReview({ clip_index: 0, verdict: "hop" }),
  makeSceneReview({ clip_index: 1, verdict: "doi", reason_codes: ["qua_toi"], note: "Cảnh này hơi tối" }),
  makeSceneReview({ clip_index: 2, verdict: "bo", reason_codes: ["lac_de"], note: null }),
  makeSceneReview({ clip_index: 3, verdict: "hop" }),
];

export function makeReviseBatch(overrides: Partial<ReviseBatchIn> = {}): ReviseBatchIn {
  return {
    scene_reviews: sceneReviewsSample.filter((review) => review.verdict !== "hop").map((r) => ({ ...r })),
    text_edits: [{ index: 1, text: "Nóng hổi, thơm lừng" }],
    marks: [{ at_ms: 4200, clip_index: 1, text: "Đoạn này hơi tối" }],
    whole_note: "Nhịp hơi chậm ở đoạn giữa",
    ...overrides,
  };
}

/* ---------- Sự kiện góp ý ---------- */

export function makeFeedbackEvent(overrides: Partial<FeedbackEvent> = {}): FeedbackEvent {
  return {
    id: uuid(900),
    created_at: FIXTURE_TIME,
    updated_at: FIXTURE_TIME,
    project_id: FIXTURE_PROJECT_ID,
    source: "editor",
    kind: "whole_note",
    concept_id: FIXTURE_IDS.concept,
    timeline_id: FIXTURE_IDS.timeline,
    render_id: null,
    clip_index: null,
    shot_index: null,
    at_ms: null,
    scene_ref: null,
    target_ref: null,
    verdict: null,
    reason_codes: [],
    reason_text: null,
    before: null,
    after: null,
    actor_id: "nguoi-dung-thu",
    actor_name: "Người dùng thử",
    batch_id: null,
    status: "applied",
    result_timeline_id: null,
    lesson_id: null,
    ...overrides,
  };
}

const eventAt = (n: number, overrides: Partial<FeedbackEvent>): FeedbackEvent =>
  makeFeedbackEvent({ id: uuid(900 + n), ...overrides });

/** Một sự kiện cho MỖI loại (16 loại ở PLAN 2.5). */
export const feedbackEventSample: FeedbackEvent[] = [
  eventAt(1, { kind: "scene_verdict", clip_index: 1, scene_ref: FIXTURE_IDS.scenes[1], verdict: "doi", reason_codes: ["qua_toi"], status: "pending" }),
  eventAt(2, { kind: "shot_verdict", source: "storyboard", timeline_id: null, shot_index: 2, verdict: "hop", status: "applied" }),
  eventAt(3, {
    kind: "text_edit", clip_index: 1, target_ref: "overlay:1",
    before: { text: "Nóng hổi từng thìa" }, after: { text: "Nóng hổi, thơm lừng" },
  }),
  eventAt(4, {
    kind: "overlay_move", target_ref: "overlay:0",
    before: { placement: { x: 0.5, y: 0.2, scale: 1.2, rotation: -6 } },
    after: { placement: { x: 0.5, y: 0.3, scale: 1.2, rotation: -6 } },
  }),
  eventAt(5, {
    kind: "overlay_style", target_ref: "overlay:0",
    before: { look: "13" }, after: { look: "20" },
  }),
  eventAt(6, {
    kind: "transition_change", clip_index: 1, target_ref: "transition:1",
    before: { transition_out: "zoom" }, after: { transition_out: "dissolve" },
  }),
  eventAt(7, { kind: "effect_change", clip_index: 1, target_ref: "sticker:clip1", before: { sticker: "yum" }, after: { sticker: "none" } }),
  eventAt(8, { kind: "scene_insert", clip_index: 2, scene_ref: FIXTURE_IDS.scenes[5], after: { clip_index: 2 } }),
  eventAt(9, { kind: "scene_remove", clip_index: 2, scene_ref: FIXTURE_IDS.scenes[2], before: { clip_index: 2 } }),
  eventAt(10, { kind: "scene_reorder", clip_index: 1, before: { clip_index: 1 }, after: { clip_index: 2 } }),
  eventAt(11, { kind: "timed_note", source: "review", clip_index: 1, at_ms: 4200, reason_text: "Đoạn này hơi tối", status: "sent", batch_id: uuid(950) }),
  eventAt(12, { kind: "whole_note", source: "review", reason_text: "Nhịp hơi chậm ở đoạn giữa", status: "sent", batch_id: uuid(950) }),
  eventAt(13, { kind: "storyboard_note", source: "storyboard", timeline_id: null, reason_text: "Mở đầu nên nhanh hơn", status: "pending" }),
  eventAt(14, { kind: "coverage_choice", source: "storyboard", timeline_id: null, shot_index: 2, after: { action: "upload" } }),
  eventAt(15, { kind: "ai_suggestion", target_ref: "suggestion:clip1", verdict: "bo", after: { used: false } }),
  eventAt(16, { kind: "report_wrong", source: "bao_sai", clip_index: 1, reason_codes: ["wrong_dish"], after: { feedback_item_id: uuid(990) } }),
];

/* ---------- Danh sách cho panel chữ (U5) ---------- */

/** Kiểu chữ và màu nhấn: lấy từ danh sách thật của màn biên tập (mã đúng của máy chủ), không chép lại. */
export const textLookOptionsFixture: TextOption[] = textOptions().looks;
export const textAccentOptionsFixture: TextOption[] = textOptions().accents;

/** Kiểu hiện = `animation` của chữ: lấy từ bảng nhãn đã đồng bộ với máy chủ (TEXT_ANIMATION_LABELS), không chép lại. */
export function makeTextOptions(overrides: Partial<TextOptions> = {}): TextOptions {
  return {
    looks: textLookOptionsFixture.map((option) => ({ ...option })),
    accents: textAccentOptionsFixture.map((option) => ({ ...option })),
    reveals: revealOptionsFromLabels(TEXT_ANIMATION_LABELS),
    ...overrides,
  };
}

export const textOptionsFixture: TextOptions = makeTextOptions();
