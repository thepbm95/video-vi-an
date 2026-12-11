import { afterEach, describe, expect, it, vi } from "vitest";
import { getFeedback, reportTimeline, retireFeedback } from "./api";

const ok = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("Báo sai: lời gọi máy chủ", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reportTimeline gửi POST tới /api/timelines/{id}/feedback", async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok({ feedback: { id: "fb-1" }, job: null, deleted: false }, 201));
    vi.stubGlobal("fetch", fetchMock);
    await reportTimeline("tl-1", { kind: "other", reason: "Sai nhịp", scenes: [], action: "none" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/timelines/tl-1/feedback");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ kind: "other", reason: "Sai nhịp", scenes: [], action: "none" });
  });

  it("getFeedback đọc trang bài học; retireFeedback gửi POST .../retire", async () => {
    // A Response body can be read once: each call gets a fresh one.
    const fetchMock = vi.fn().mockImplementation(async () => ok({ items: [], total: 0, limit: 50, offset: 50 }));
    vi.stubGlobal("fetch", fetchMock);
    await getFeedback({ limit: 50, offset: 50 });
    expect(fetchMock.mock.calls[0][0]).toBe("/api/feedback?limit=50&offset=50");
    await retireFeedback("fb-1");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/feedback/fb-1/retire");
    expect(fetchMock.mock.calls[1][1].method).toBe("POST");
  });
});
