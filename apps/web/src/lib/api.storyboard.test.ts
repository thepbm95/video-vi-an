import { afterEach, describe, expect, it, vi } from "vitest";
import { putSuggestionUse, reviseIdea } from "./api";

const ok = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("Bảng phân cảnh: lưu quyết định gợi ý và sửa ý tưởng chưa có bảng", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("putSuggestionUse gửi PUT tới .../storyboard/suggestions/{cảnh}/{gợi ý} với {used}", async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok({ concept_id: "c1", shots: [] }));
    vi.stubGlobal("fetch", fetchMock);
    await putSuggestionUse("c1", 2, 1, true);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/concepts/c1/storyboard/suggestions/2/1");
    expect(init.method).toBe("PUT");
    expect(JSON.parse(init.body)).toEqual({ used: true });
  });

  it("reviseIdea gửi POST tới .../revise-idea với {note} và trả việc của AI", async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok({ id: "job-1", kind: "concept_generate", status: "queued" }, 202));
    vi.stubGlobal("fetch", fetchMock);
    const job = await reviseIdea("c1", "Bỏ cảnh khách cắn chả");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/concepts/c1/revise-idea");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ note: "Bỏ cảnh khách cắn chả" });
    expect(job.id).toBe("job-1");
  });
});
