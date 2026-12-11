import { describe, expect, it } from "vitest";
import type { ReviewDetail } from "@/lib/api";
import { findBannedWords } from "@/lib/labels";
import { asTimelineDetail, makeEditorTimeline, makeEditorTimelineWithSourceText, SOURCE_TEXT_CLIP_INDEX } from "../editorFixtures";
import { NO_REVIEW, flaggedScenes, hasViewableBuild, reviewInfoOf } from "./aiModel";

const review = (over: Partial<ReviewDetail> = {}): ReviewDetail =>
  ({
    id: "r-1",
    status: "awaiting_human_review",
    timeline_id: "tl-1",
    hashtags: [],
    history: [],
    technical: { review: { findings: [{ code: "text_overflow", severity: "error", at_ms: 4200 }, { code: "audio_silent", severity: "warning" }] } },
    editorial: { result: { summary: "Video gọn, nhịp ổn.", issues: [{ code: "weak_ending", severity: "warning" }] } },
    warnings: [],
    review_url: "/api/reviews/r-1/video",
    preview_url: "/api/reviews/r-1/preview",
    ...over,
  }) as unknown as ReviewDetail;

describe("reviewInfoOf: kết quả AI kiểm thành dữ liệu cho màn Biên tập", () => {
  it("không có bản dựng: không bịa gì", () => {
    expect(reviewInfoOf(null)).toBe(NO_REVIEW);
    expect(reviewInfoOf(undefined)).toBe(NO_REVIEW);
    expect(NO_REVIEW).toMatchObject({ hasRender: false, videoUrl: null, points: [], items: [], failure: null });
  });

  it("có bản dựng: video, điểm có giờ, câu tiếng Việt, tóm tắt", () => {
    const info = reviewInfoOf(review());
    expect(info.hasRender).toBe(true);
    expect(info.videoUrl).toBe("/api/reviews/r-1/video");
    expect(info.points).toEqual([{ text: "Chữ trên hình bị tràn khung", serious: true, atMs: 4200 }]);
    expect(info.items.map((item) => item.text)).toEqual(["Chữ trên hình bị tràn khung (lúc 00:04)", "Video không có tiếng", "Đoạn kết chưa đủ hấp dẫn"]);
    expect(info.summary).toBe("Video gọn, nhịp ổn.");
    expect(info.failure).toBeNull();
    for (const item of info.items) expect(findBannedWords(item.text)).toEqual([]);
  });

  it("không có review_url thì dùng bản dựng thử; không có cả hai thì null", () => {
    expect(reviewInfoOf(review({ review_url: null })).videoUrl).toBe("/api/reviews/r-1/preview");
    expect(reviewInfoOf(review({ review_url: null, preview_url: null })).videoUrl).toBeNull();
  });

  it("U-state: hướng dẫn chỉ coi là 'đã có bản dựng' khi bản dựng xem được; bản dựng lỗi thì chưa", () => {
    expect(hasViewableBuild(NO_REVIEW)).toBe(false);
    expect(hasViewableBuild(reviewInfoOf(review()))).toBe(true);
    expect(hasViewableBuild(reviewInfoOf(review({ status: "failed", last_error: "Không đủ cảnh để dựng." })))).toBe(false);
  });

  it("bản dựng hỏng: lý do bằng lời, câu kỹ thuật thì dùng câu thay thế", () => {
    expect(reviewInfoOf(review({ status: "failed", last_error: "Không đủ cảnh để dựng." })).failure).toBe("Không đủ cảnh để dựng.");
    expect(reviewInfoOf(review({ status: "failed", last_error: "Traceback (most recent call last) ffmpeg exit 1" })).failure).toBe("Máy chưa dựng được video này.");
  });
});

describe("flaggedScenes: cảnh AI báo", () => {
  it("không có chữ gốc, không có điểm: không cảnh nào", () => {
    expect(flaggedScenes(asTimelineDetail(makeEditorTimeline()))).toEqual([]);
  });

  it("cảnh có chữ gốc được báo", () => {
    expect(flaggedScenes(asTimelineDetail(makeEditorTimelineWithSourceText()))).toEqual([SOURCE_TEXT_CLIP_INDEX]);
  });

  it("điểm AI có giờ báo đúng cảnh đang phát ở giờ đó; gộp không trùng, tăng dần", () => {
    const detail = asTimelineDetail(makeEditorTimelineWithSourceText());
    const [first, second] = detail.lineage.clips;
    const points = [
      { text: "a", serious: false, atMs: second.timeline_in_ms + 10 },
      { text: "b", serious: true, atMs: first.timeline_in_ms + 5 },
    ];
    expect(flaggedScenes(detail, points)).toEqual([first.index, second.index]);
  });
});
