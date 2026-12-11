import { afterEach, describe, expect, it, vi } from "vitest";
import { getJobCountsByKind } from "./api";

const ok = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const zero = { queued: 0, running: 0, succeeded: 0, failed: 0 };

describe("getJobCountsByKind: một lời gọi cho nhiều loại tác vụ", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("ba loại chỉ gửi một yêu cầu tới /api/jobs/counts và trả đủ số đếm kèm tổng", async () => {
    const fetchMock = vi.fn().mockImplementation(async () =>
      ok({
        source_import: { ...zero, succeeded: 94 },
        source_analyze: { ...zero, succeeded: 54, queued: 39, running: 1 },
        source_index: { ...zero, failed: 2 },
      })
    );
    vi.stubGlobal("fetch", fetchMock);
    const counts = await getJobCountsByKind(["source_import", "source_analyze", "source_index"]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe(
      "/api/jobs/counts?kind=source_import&kind=source_analyze&kind=source_index"
    );
    expect(counts.source_import).toEqual({ ...zero, succeeded: 94, total: 94 });
    expect(counts.source_analyze).toEqual({ queued: 39, running: 1, succeeded: 54, failed: 0, total: 94 });
    expect(counts.source_index).toEqual({ ...zero, failed: 2, total: 2 });
  });

  it("loại không có trong câu trả lời được đọc là toàn số 0", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => ok({ source_import: { ...zero, queued: 1 } })));
    const counts = await getJobCountsByKind(["source_import", "source_index"]);
    expect(counts.source_index).toEqual({ ...zero, total: 0 });
    expect(counts.source_import).toEqual({ ...zero, queued: 1, total: 1 });
  });

  it("số clip lỗi (failed_clips) đi kèm loại nguồn nhập, các loại khác không có", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async () =>
        ok({
          source_import: { ...zero, failed: 5, failed_clips: 2 },
          source_analyze: { ...zero, failed: 1 },
        })
      )
    );
    const counts = await getJobCountsByKind(["source_import", "source_analyze"]);
    expect(counts.source_import).toEqual({ ...zero, failed: 5, total: 5, failedClips: 2 });
    expect(counts.source_analyze.failedClips).toBeUndefined();
  });

  it("lỗi máy chủ thì báo lỗi, không trả số giả", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => new Response("{}", { status: 500 })));
    await expect(getJobCountsByKind(["source_import"])).rejects.toBeDefined();
  });
});
