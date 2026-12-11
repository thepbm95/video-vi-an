import { afterEach, describe, expect, it, vi } from "vitest";
import { audioMimeTypeFor, getTimelineDetail, uploadVoiceover } from "./api";

describe("uploadVoiceover", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("gửi bản ghi âm dạng nhị phân thô tới /voiceover với kiểu âm thanh đã khai báo", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ upload_id: "a".repeat(32), size: 5 }), {
        status: 201,
        headers: { "content-type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);
    const file = new File(["ID3xx"], "loi-doc.mp3", { type: "audio/mpeg" });

    const out = await uploadVoiceover("tl-1", file);

    expect(out).toEqual({ upload_id: "a".repeat(32), size: 5 });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/timelines/tl-1/voiceover");
    expect(init.method).toBe("POST");
    expect(init.body).toBe(file);
    expect(new Headers(init.headers).get("Content-Type")).toBe("audio/mpeg");
  });

  it("đoán kiểu âm thanh theo đuôi tệp khi trình duyệt không khai báo", () => {
    expect(audioMimeTypeFor(new File(["x"], "ghi-am.M4A", { type: "" }))).toBe("audio/mp4");
    expect(audioMimeTypeFor(new File(["x"], "ghi-am.wav", { type: "" }))).toBe("audio/wav");
    expect(audioMimeTypeFor(new File(["x"], "a.mp3", { type: "audio/x-wav; codecs=1" }))).toBe(
      "audio/x-wav"
    );
  });

  it("getTimelineDetail đọc GET /api/timelines/{id}", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: "tl-1" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);
    await getTimelineDetail("tl-1");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/timelines/tl-1");
  });
});
