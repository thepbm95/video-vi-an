import { describe, expect, it } from "vitest";
import type { JobOut, TimelineDetail } from "@/lib/api";
import { renderJobFailed, renderSettled } from "./renderWatch";

const tl = (render_status: TimelineDetail["render_status"]) => ({ render_status }) as TimelineDetail;
const job = (status: JobOut["status"]) => ({ status }) as JobOut;

describe("renderWatch: khi nào lần dựng này thật sự xong", () => {
  it("job dựng còn chờ/đang chạy thì chưa xong, kể cả khi trạng thái cũ là lỗi", () => {
    expect(renderSettled({ timeline: tl("failed"), job: job("queued") })).toBe(false);
    expect(renderSettled({ timeline: tl("failed"), job: job("running") })).toBe(false);
  });

  it("job dựng lỗi thì xong (thất bại)", () => {
    const snap = { timeline: tl(null), job: job("failed") };
    expect(renderSettled(snap)).toBe(true);
    expect(renderJobFailed(snap)).toBe(true);
  });

  it("sau đó theo trạng thái video: còn đang dựng thì chờ, tới chờ duyệt/duyệt/lỗi thì xong", () => {
    expect(renderSettled({ timeline: tl("rendering_review"), job: job("succeeded") })).toBe(false);
    expect(renderSettled({ timeline: tl("editorial_qc"), job: null })).toBe(false);
    expect(renderSettled({ timeline: tl("awaiting_human_review"), job: job("succeeded") })).toBe(true);
    expect(renderSettled({ timeline: tl("approved"), job: null })).toBe(true);
    expect(renderSettled({ timeline: tl("failed"), job: null })).toBe(true);
    expect(renderSettled({ timeline: tl(null), job: null })).toBe(true);
    expect(renderJobFailed({ timeline: tl("failed"), job: null })).toBe(false);
  });
});
