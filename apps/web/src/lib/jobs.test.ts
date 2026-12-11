import { describe, expect, it } from "vitest";
import { isClaudeWaiting, isJobFinished, resultTimelineId } from "./jobs";

describe("jobs helpers", () => {
  it("xong khi thành công, lỗi hoặc huỷ", () => {
    expect(isJobFinished({ status: "queued" })).toBe(false);
    expect(isJobFinished({ status: "running" })).toBe(false);
    expect(isJobFinished({ status: "succeeded" })).toBe(true);
    expect(isJobFinished({ status: "failed" })).toBe(true);
    expect(isJobFinished({ status: "cancelled" })).toBe(true);
  });

  it("chỉ đọc timeline_id khi là chuỗi thật", () => {
    expect(resultTimelineId({ result: { timeline_id: "tl-9" } })).toBe("tl-9");
    expect(resultTimelineId({ result: { timeline_id: 5 } })).toBeNull();
    expect(resultTimelineId({ result: null })).toBeNull();
    expect(resultTimelineId({})).toBeNull();
  });
});

describe("chờ Claude", () => {
  it("chỉ là chờ Claude khi còn trong hàng chờ và máy chủ báo giờ chạy lại", () => {
    expect(isClaudeWaiting({ status: "queued", waiting_until: "2026-11-07T06:32:00Z" })).toBe(true);
    expect(isClaudeWaiting({ status: "queued", waiting_until: null })).toBe(false);
    expect(isClaudeWaiting({ status: "queued" })).toBe(false);
    expect(isClaudeWaiting({ status: "running", waiting_until: "2026-11-07T06:32:00Z" })).toBe(false);
    expect(isClaudeWaiting({ status: "failed", waiting_until: "2026-11-07T06:32:00Z" })).toBe(false);
  });
});
