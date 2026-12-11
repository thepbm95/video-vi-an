import { describe, expect, it } from "vitest";
import type { TimelineSummary } from "@/lib/api";
import { ideaCheckChip, ideaScriptChip, ideaVideoChip } from "./ideaChips";

const timeline = (over: Partial<TimelineSummary> = {}): TimelineSummary => ({
  id: "t",
  concept_id: "c",
  script_id: "s",
  duration_ms: 1000,
  validation_status: "valid",
  needs_claim_review: false,
  featured: false,
  created_at: "2026-11-06T00:00:00Z",
  ...over,
});

describe("chip của thẻ ý tưởng dùng đúng bảng thuật ngữ", () => {
  it("kịch bản: đã có / đang viết / chưa có", () => {
    expect(ideaScriptChip("scripted")).toEqual({ label: "Đã có kịch bản", tone: "green" });
    expect(ideaScriptChip("scripting")).toEqual({ label: "Đang viết kịch bản", tone: "amber" });
    expect(ideaScriptChip("none")).toEqual({ label: "Chưa có kịch bản", tone: "gray" });
  });

  it("kiểm tra ý tưởng: chỉ khi có kịch bản", () => {
    expect(ideaCheckChip(undefined)).toBeNull();
    expect(ideaCheckChip(timeline())).toEqual({ label: "Hợp lệ", tone: "green" });
    expect(ideaCheckChip(timeline({ validation_status: "human_review" }))).toEqual({
      label: "Cần xác nhận ý tưởng",
      tone: "amber",
    });
    expect(ideaCheckChip(timeline({ validation_status: "invalid" }))?.tone).toBe("red");
    expect(ideaCheckChip(timeline({ validation_status: "pending" }))?.label).toBe("Đang kiểm tra");
  });

  it("video: một bộ trạng thái duy nhất", () => {
    expect(ideaVideoChip(undefined)).toBeNull();
    expect(ideaVideoChip(timeline())).toEqual({ label: "Chưa dựng", tone: "gray" });
    expect(ideaVideoChip(timeline({ render_status: "queued" }))).toEqual({ label: "Đang dựng", tone: "amber" });
    expect(ideaVideoChip(timeline({ render_status: "awaiting_human_review" }))).toEqual({ label: "Chờ duyệt", tone: "amber" });
    expect(ideaVideoChip(timeline({ render_status: "approved" }))).toEqual({ label: "Đã duyệt", tone: "green" });
    expect(ideaVideoChip(timeline({ render_status: "revision_requested" }))?.label).toBe("Cần sửa");
    expect(ideaVideoChip(timeline({ render_status: "rejected" }))).toEqual({ label: "Bị từ chối", tone: "red" });
    expect(ideaVideoChip(timeline({ render_status: "failed" }))).toEqual({ label: "Lỗi khi dựng", tone: "red" });
  });
});
