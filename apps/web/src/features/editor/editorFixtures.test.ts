import { describe, expect, it } from "vitest";
import type { TimelineDetail } from "@/lib/api";
import type { operations } from "@/lib/generated";
import { findBannedWords } from "@/lib/labels";
import { readTimelineBeats, readTimelineEffects, readTimelinePlan } from "@/features/create/timelinePlan";
import {
  editorTimeline,
  feedbackEventSample,
  legacyEditorTimeline,
  makeCoverage,
  makeEditorTimeline,
  makeFeedbackEvent,
  makeOverlay,
  makePlacement,
  makeReviseBatch,
  makeSceneReview,
  makeStoryboard,
  sceneReviewsSample,
  storyboardCovered,
  storyboardMissing,
} from "./editorFixtures";
import type { EditorTimelineDetail, FeedbackEventKind, Placement } from "./editorFixtures.types";
import { PLACEMENT_LIMITS } from "./editorFixtures.types";

const SOFT = ["cut", "match_cut", "dissolve", "fade_black", "blur"];
const ALL_KINDS: FeedbackEventKind[] = [
  "scene_verdict", "shot_verdict", "text_edit", "overlay_move", "overlay_style", "transition_change",
  "effect_change", "scene_insert", "scene_remove", "scene_reorder", "timed_note", "whole_note",
  "storyboard_note", "coverage_choice", "ai_suggestion", "report_wrong",
];

/** Mọi loại góp ý máy chủ nhận (generated.ts) đều có trong `FeedbackEventKind`, và ngược lại: tsc kiểm, lệch thì không biên dịch được. */
type GeneratedKind = NonNullable<NonNullable<operations["feedback_get_feedback_events"]["parameters"]["query"]>["kind"]>[number];
type Same<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;
const kindsMatchGenerated: Same<GeneratedKind, FeedbackEventKind> = true;

function placementsOf(detail: EditorTimelineDetail): Placement[] {
  const found: Placement[] = [];
  for (const overlay of detail.data.tracks.text) if (overlay.placement) found.push(overlay.placement);
  for (const clip of detail.data.tracks.video) found.push(...Object.values(clip.placements ?? {}));
  if (detail.data.checklist_at) found.push(detail.data.checklist_at);
  return found;
}

/** Chữ người xem đọc được trong bộ giả: các khoá chứa chữ hiển thị (không phải id hay mã). */
const VISIBLE_KEYS = new Set([
  "text", "title", "hook", "caption", "content", "on_screen_text", "description", "reason", "reason_text",
  "note", "summary", "label", "whole_note", "editor_notes", "actor_name",
]);
function visibleStrings(value: unknown, key = ""): string[] {
  if (typeof value === "string") return VISIBLE_KEYS.has(key) ? [value] : [];
  if (Array.isArray(value)) return value.flatMap((item) => visibleStrings(item, key));
  if (value && typeof value === "object") {
    return Object.entries(value).flatMap(([k, v]) => visibleStrings(v, k));
  }
  return [];
}

describe("editorFixtures: kịch bản giả", () => {
  it("gán được cho TimelineDetail và Lineage của generated.ts (kiểm bằng tsc)", () => {
    const detail: TimelineDetail = editorTimeline;
    const lineage: TimelineDetail["lineage"] = detail.lineage;
    expect(lineage.timeline_id).toBe(detail.id);
  });

  it("các cảnh nối liền nhau, tổng thời lượng khớp, lineage khớp data.tracks.video", () => {
    const { data, lineage } = editorTimeline;
    const clips = data.tracks.video;
    let cursor = 0;
    clips.forEach((clip, index) => {
      expect(clip.timeline_in_ms).toBe(cursor);
      cursor += clip.source_out_ms - clip.source_in_ms;
      const line = lineage.clips[index];
      expect(line.index).toBe(index);
      expect(line.scene_id).toBe(clip.scene_id);
      expect(line.source_in_ms).toBe(clip.source_in_ms);
      expect(line.source_out_ms).toBe(clip.source_out_ms);
      expect(line.timeline_in_ms).toBe(clip.timeline_in_ms);
      expect(line.duration_ms).toBe(clip.source_out_ms - clip.source_in_ms);
      expect(line.scene?.id).toBe(clip.scene_id);
      expect(line.scene?.keyframe_urls.length).toBeGreaterThan(0);
    });
    expect(lineage.clips).toHaveLength(clips.length);
    expect(editorTimeline.duration_ms).toBe(cursor);
    expect(data.target_duration_ms).toBe(cursor);
  });

  it("chữ nằm trong thời lượng video và có thứ tự thời gian hợp lệ", () => {
    for (const overlay of editorTimeline.data.tracks.text) {
      expect(overlay.end_ms).toBeGreaterThan(overlay.start_ms);
      expect(overlay.end_ms).toBeLessThanOrEqual(editorTimeline.duration_ms);
    }
  });

  it("có placement, look, accent, font_pack, checklist_at và placements của cảnh; mọi placement trong giới hạn", () => {
    const placed = placementsOf(editorTimeline);
    expect(placed.length).toBeGreaterThanOrEqual(4);
    for (const p of placed) {
      expect(p.x).toBeGreaterThanOrEqual(PLACEMENT_LIMITS.x[0]);
      expect(p.x).toBeLessThanOrEqual(PLACEMENT_LIMITS.x[1]);
      expect(p.y).toBeGreaterThanOrEqual(PLACEMENT_LIMITS.y[0]);
      expect(p.y).toBeLessThanOrEqual(PLACEMENT_LIMITS.y[1]);
      expect(p.scale).toBeGreaterThanOrEqual(PLACEMENT_LIMITS.scale[0]);
      expect(p.scale).toBeLessThanOrEqual(PLACEMENT_LIMITS.scale[1]);
      expect(p.rotation).toBeGreaterThanOrEqual(PLACEMENT_LIMITS.rotation[0]);
      expect(p.rotation).toBeLessThanOrEqual(PLACEMENT_LIMITS.rotation[1]);
    }
    const overlays = editorTimeline.data.tracks.text;
    expect(overlays.some((o) => o.placement && o.look && o.accent)).toBe(true);
    expect(editorTimeline.data.font_pack).toBeTruthy();
    expect(editorTimeline.data.checklist_at).toBeTruthy();
    expect(editorTimeline.data.tracks.video.some((c) => c.placements && Object.keys(c.placements).length > 0)).toBe(true);
  });

  it("có cả chữ cũ (không placement) để thử đường tương thích", () => {
    expect(editorTimeline.data.tracks.text.some((o) => o.placement == null && o.look == null)).toBe(true);
  });

  it("bản cũ không có khoá mới nào (giữ nguyên dạng JSON đã nén)", () => {
    const json = JSON.stringify(legacyEditorTimeline.data);
    for (const key of ["placement", "placements", "look", "accent", "font_pack", "checklist_at"]) {
      expect(json).not.toContain(`"${key}"`);
    }
    expect(JSON.stringify(editorTimeline.data)).toContain('"placement"');
  });

  it("luật nhà: chuyển cảnh mạnh tối đa 2 (không tính cảnh cuối), cảnh cuối là cut", () => {
    for (const detail of [editorTimeline, legacyEditorTimeline]) {
      const clips = detail.data.tracks.video;
      const strong = clips.slice(0, -1).filter((c) => !SOFT.includes(c.transition_out));
      expect(strong.length).toBeLessThanOrEqual(2);
      expect(clips[clips.length - 1].transition_out).toBe("cut");
    }
  });

  it("các hàm đọc có sẵn của màn tạo video đọc được bộ giả", () => {
    const plan = readTimelinePlan(editorTimeline);
    expect(plan.overlays).toHaveLength(editorTimeline.data.tracks.text.length);
    expect(plan.overlays[0].text).toBe(editorTimeline.data.tracks.text[0].text);
    const beats = readTimelineBeats(editorTimeline);
    expect(beats.length).toBeGreaterThan(0);
    const allSceneIds = editorTimeline.data.tracks.video.map((c) => c.scene_id);
    expect(beats.flatMap((b) => b.sceneIds)).toEqual(allSceneIds);
    const effects = readTimelineEffects(editorTimeline);
    expect(effects.clips).toHaveLength(editorTimeline.data.tracks.video.length);
  });

  it("makeEditorTimeline trả bản mới mỗi lần, sửa bản này không đụng bản kia", () => {
    const a = makeEditorTimeline();
    const b = makeEditorTimeline();
    a.data.tracks.text[0].text = "Đã đổi";
    expect(b.data.tracks.text[0].text).not.toBe("Đã đổi");
    expect(editorTimeline.data.tracks.text[0].text).not.toBe("Đã đổi");
  });

  it("makeOverlay và makePlacement nhận ghi đè", () => {
    expect(makePlacement({ rotation: -12 }).rotation).toBe(-12);
    const overlay = makeOverlay({ text: "Chữ thử", look: "kieu_thu" });
    expect(overlay.text).toBe("Chữ thử");
    expect(overlay.look).toBe("kieu_thu");
  });
});

describe("editorFixtures: bảng phân cảnh và kiểm kho cảnh", () => {
  it("bảng đủ cảnh: không thiếu, mọi cảnh lấy từ kho có ảnh, tổng giây khớp", () => {
    const board = storyboardCovered;
    expect(board.shots.length).toBeGreaterThan(0);
    expect(board.shots.length).toBeLessThanOrEqual(12);
    expect(board.coverage.missing).toEqual([]);
    expect(board.coverage.covered.map((c) => c.shot_index)).toEqual(board.shots.map((_, i) => i));
    for (const shot of board.shots) {
      expect(shot.source).toBe("library");
      expect(shot.scene_id).toBeTruthy();
      expect(shot.keyframe_url).toMatch(/^\/api\/media\/keyframe-.+-\d+$/);
    }
    expect(board.shot_count).toBe(board.shots.length);
    expect(board.duration_ms).toBe(board.shots.reduce((sum, s) => sum + s.duration_ms, 0));
    expect(board.status).toBe("shortlisted");
  });

  it("bảng thiếu cảnh: mỗi chỗ thiếu trỏ đúng một cảnh chưa có, không cảnh ảo, đủ 4 đề nghị", () => {
    const board = storyboardMissing;
    expect(board.coverage.missing.length).toBeGreaterThan(0);
    const covered = board.coverage.covered.map((c) => c.shot_index);
    const missing = board.coverage.missing.map((m) => m.shot_index);
    expect([...covered, ...missing].sort((a, b) => a - b)).toEqual(board.shots.map((_, i) => i));
    for (const gap of board.coverage.missing) {
      const shot = board.shots[gap.shot_index];
      expect(shot.source).toBe("pending");
      expect(shot.scene_id).toBeNull();
      expect(shot.keyframe_url).toBeNull();
      expect(gap.description).toBe(shot.content);
      expect(gap.shot_query.length).toBeLessThanOrEqual(120);
      expect(gap.best_score).toBeGreaterThanOrEqual(0);
      expect(gap.best_score).toBeLessThanOrEqual(1);
      expect(gap.reason.length).toBeGreaterThan(0);
    }
    expect(board.coverage.suggestions.map((s) => s.action).sort()).toEqual(["animated", "edit_idea", "flow", "upload"]);
  });

  it("makeStoryboard và makeCoverage nhận ghi đè", () => {
    expect(makeStoryboard({ title: "Bảng thử" }).title).toBe("Bảng thử");
    expect(makeCoverage({ missing: [] }).missing).toEqual([]);
  });

  it("chữ không chứa tên món bịa: cảnh đòi món để null (Thiếu ở nguồn)", () => {
    for (const shot of [...storyboardCovered.shots, ...storyboardMissing.shots]) {
      expect(shot.needs_dish ?? null).toBeNull();
    }
  });
});

describe("editorFixtures: duyệt từng cảnh và góp ý", () => {
  it("duyệt cảnh trỏ đúng cảnh trong kịch bản, giá trị verdict hợp lệ", () => {
    expect(sceneReviewsSample.length).toBeGreaterThanOrEqual(3);
    const verdicts = new Set(sceneReviewsSample.map((r) => r.verdict));
    expect(verdicts).toEqual(new Set(["hop", "doi", "bo"]));
    for (const review of sceneReviewsSample) {
      expect(review.clip_index).toBeGreaterThanOrEqual(0);
      expect(review.clip_index).toBeLessThan(editorTimeline.data.tracks.video.length);
    }
    expect(makeSceneReview({ verdict: "bo" }).verdict).toBe("bo");
  });

  it("gói gửi gom có đủ bốn phần", () => {
    const batch = makeReviseBatch();
    expect(batch.scene_reviews.length).toBeGreaterThan(0);
    expect(batch.text_edits.length).toBeGreaterThan(0);
    expect(batch.marks.length).toBeGreaterThan(0);
    expect(batch.whole_note).toBeTruthy();
    for (const mark of batch.marks) expect(mark.at_ms).toBeLessThanOrEqual(editorTimeline.duration_ms);
  });

  it("FeedbackEventKind khớp loại góp ý của generated.ts (kiểm bằng tsc)", () => {
    expect(kindsMatchGenerated).toBe(true);
  });

  it("mẫu sự kiện góp ý phủ đủ mọi loại, đủ trường theo bảng feedback_events", () => {
    expect(feedbackEventSample.map((e) => e.kind).sort()).toEqual([...ALL_KINDS].sort());
    for (const event of feedbackEventSample) {
      expect(event.project_id).toBe("vi-an");
      expect(["storyboard", "editor", "review", "bao_sai", "create"]).toContain(event.source);
      expect(["applied", "pending", "sent", "resolved", "discarded"]).toContain(event.status);
      expect(event.reason_codes).toBeInstanceOf(Array);
      expect(event.actor_id).toBeTruthy();
      expect(event.actor_name).toBeTruthy();
      if (event.reason_text) expect(event.reason_text.length).toBeLessThanOrEqual(1000);
      if (event.verdict) expect(["hop", "doi", "bo"]).toContain(event.verdict);
    }
  });

  it("sự kiện sửa tay có trước/sau và sự kiện gửi AI có batch_id", () => {
    const move = feedbackEventSample.find((e) => e.kind === "overlay_move")!;
    expect(move.before).not.toBeNull();
    expect(move.after).not.toBeNull();
    expect(makeFeedbackEvent({ kind: "whole_note", status: "sent", batch_id: "b-1" }).batch_id).toBe("b-1");
  });
});

describe("editorFixtures: chữ hiển thị", () => {
  it("tiếng Việt và không dính từ cấm", () => {
    const strings = visibleStrings([
      editorTimeline, legacyEditorTimeline, storyboardCovered, storyboardMissing, sceneReviewsSample,
      makeReviseBatch(), feedbackEventSample,
    ]);
    expect(strings.length).toBeGreaterThan(20);
    for (const text of strings) expect(findBannedWords(text)).toEqual([]);
  });
});
