import { describe, expect, it } from "vitest";
import type { ClaimView } from "@/lib/api";
import { ideaNeedsReview, ideaReviewReason, isUnconfirmedClaim, renderBlockers } from "./renderGate";

const claim = (over: Partial<ClaimView> = {}): ClaimView => ({
  index: 0,
  text: "Món Chả Cá Lăng",
  kind: "dish_name",
  dish_name: "Chả Cá Lăng",
  evidence: [],
  human_review: true,
  approved: false,
  blocking: true,
  ...over,
});

describe("renderGate: lý do khoá nút Dựng video, bằng lời thường", () => {
  it("LUẬT CỨNG: món chưa xác thực (blocking && !approved) chặn dựng", () => {
    expect(isUnconfirmedClaim(claim())).toBe(true);
    expect(isUnconfirmedClaim(claim({ approved: true }))).toBe(false);
    expect(isUnconfirmedClaim(claim({ blocking: false }))).toBe(false);
    expect(
      renderBlockers({ claims: [claim(), claim({ index: 1 }), claim({ index: 2, approved: true })], ideaPending: false, renderStatus: null })
    ).toEqual(["Còn 2 món cần xác nhận ở trên"]);
  });

  it("ý tưởng cần xác nhận, video đang dựng hoặc đã dựng xong cũng khoá", () => {
    expect(renderBlockers({ claims: [], ideaPending: true, renderStatus: null })).toEqual([
      "Cần bấm “Đồng ý” cho ý tưởng ở trên",
    ]);
    expect(renderBlockers({ claims: [], ideaPending: false, renderStatus: "rendering_review" })).toEqual([
      "Video đang được dựng, xem ở bước Dựng & tải",
    ]);
    expect(renderBlockers({ claims: [], ideaPending: false, renderStatus: "awaiting_human_review" })).toEqual([
      "Video đã dựng xong, xem ở bước Dựng & tải",
    ]);
  });

  it("dựng lỗi, cần sửa hoặc bị từ chối thì dựng lại được", () => {
    for (const status of [null, "failed", "revision_requested", "rejected"] as const) {
      expect(renderBlockers({ claims: [], ideaPending: false, renderStatus: status })).toEqual([]);
    }
  });
});

describe("ideaNeedsReview: chỉ khi API nói chính ý tưởng cần duyệt", () => {
  it("chỉ khi validation_report.concept_human_review bật và chưa có concept_review", () => {
    expect(ideaNeedsReview(null)).toBe(false);
    expect(ideaNeedsReview(undefined)).toBe(false);
    expect(ideaNeedsReview({})).toBe(false);
    // human_review caused by a dish claim only: the idea itself is fine.
    expect(ideaNeedsReview({ claims: [{ status: "unverified" }] })).toBe(false);
    expect(ideaNeedsReview({ concept_human_review: true })).toBe(true);
    expect(ideaNeedsReview({ concept_human_review: true, concept_review: { by: "u1" } })).toBe(false);
  });
});

describe("ideaReviewReason: lý do AI ghi, chỉ là chữ thường", () => {
  it("lấy câu AI ghi, gọn một dòng", () => {
    expect(ideaReviewReason({ concept_review_reason: "  Chưa rõ  \n món " })).toBe("Chưa rõ món");
  });
  it("thiếu, rỗng hoặc không phải chữ thì không có lý do", () => {
    expect(ideaReviewReason(null)).toBeNull();
    expect(ideaReviewReason({})).toBeNull();
    expect(ideaReviewReason({ concept_review_reason: "   " })).toBeNull();
    expect(ideaReviewReason({ concept_review_reason: 5 })).toBeNull();
    expect(ideaReviewReason({ concept_review_reason: { a: 1 } })).toBeNull();
  });
  it("cắt ở 200 ký tự", () => {
    expect(ideaReviewReason({ concept_review_reason: "a".repeat(500) })).toHaveLength(200);
  });
});
