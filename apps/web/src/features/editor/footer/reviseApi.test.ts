import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import type { ReviseBatchIn } from "../editorFixtures.types";
import { getRevisionJob, getTimelineDiff, isBatchEmpty, reviseBatch, reviseErrorText, toWireBatch } from "./reviseApi";

const api = vi.hoisted(() => ({ apiRequest: vi.fn(), getJobDetail: vi.fn() }));
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, apiRequest: api.apiRequest, getJobDetail: api.getJobDetail };
});

const batch = (over: Partial<ReviseBatchIn> = {}): ReviseBatchIn => ({
  scene_reviews: [],
  text_edits: [],
  marks: [],
  whole_note: null,
  ...over,
});

beforeEach(() => {
  api.apiRequest.mockReset();
  api.getJobDetail.mockReset();
});

describe("toWireBatch: đổi nội dung gửi sang đúng dạng máy chủ nhận", () => {
  it("chữ sửa dùng `index` thẳng từ mô hình (máy chủ cấm trường lạ như overlay_index)", () => {
    const wire = toWireBatch(batch({ text_edits: [{ index: 2, text: "Cơm nhà" }] }));
    expect(wire.text_edits).toEqual([{ index: 2, text: "Cơm nhà" }]);
    expect(JSON.stringify(wire)).not.toContain("overlay_index");
  });

  it("cảnh có quyết định giữ nguyên; mốc theo giây và ghi chú cả video đi thẳng", () => {
    const wire = toWireBatch(
      batch({
        scene_reviews: [{ clip_index: 1, verdict: "doi", reason_codes: ["tay_che"], note: "Tay che món" }],
        marks: [{ at_ms: 3200, clip_index: 1, text: "Chậm quá" }],
        whole_note: "Nhạc hơi to",
      })
    );
    expect(wire.scene_reviews).toEqual([{ clip_index: 1, verdict: "doi", reason_codes: ["tay_che"], note: "Tay che món" }]);
    expect(wire.marks).toEqual([{ at_ms: 3200, clip_index: 1, text: "Chậm quá" }]);
    expect(wire.whole_note).toBe("Nhạc hơi to");
  });

  it("cảnh chưa xem mà có ghi chú gửi verdict null kèm ghi chú (E2a-fix), KHÔNG gộp vào ghi chú cả video", () => {
    const wire = toWireBatch(
      batch({
        scene_reviews: [
          { clip_index: 0, verdict: null, reason_codes: [], note: "Chữ che mặt" },
          { clip_index: 2, verdict: "bo", reason_codes: [], note: null },
        ],
        whole_note: "Nhạc hơi to",
      })
    );
    expect(wire.scene_reviews).toEqual([
      { clip_index: 0, verdict: null, reason_codes: [], note: "Chữ che mặt" },
      { clip_index: 2, verdict: "bo", reason_codes: [], note: null },
    ]);
    expect(wire.whole_note).toBe("Nhạc hơi to");
  });

  it("ghi chú cả video dài tối đa 1000 ký tự và bản vào không bị sửa", () => {
    const input = batch({ whole_note: "x".repeat(1200), scene_reviews: [{ clip_index: 0, verdict: null, reason_codes: [], note: "ghi" }] });
    const copy = JSON.parse(JSON.stringify(input));
    expect(toWireBatch(input).whole_note?.length).toBe(1000);
    expect(input).toEqual(copy);
  });

  it("không có gì thì whole_note là null", () => {
    expect(toWireBatch(batch()).whole_note).toBeNull();
  });
});

describe("isBatchEmpty: chỉ chuyển cảnh / hiệu ứng (đã áp ngay) thì không có gì để gửi", () => {
  it("rỗng khi không có cảnh, chữ, ghi chú khi xem hay ghi chú chung", () => {
    expect(isBatchEmpty(batch())).toBe(true);
  });

  it.each([
    ["quyết định cảnh", batch({ scene_reviews: [{ clip_index: 0, verdict: "doi", reason_codes: [], note: null }] })],
    ["ghi chú cảnh chưa xem", batch({ scene_reviews: [{ clip_index: 0, verdict: null, reason_codes: [], note: "ghi" }] })],
    ["chữ sửa", batch({ text_edits: [{ index: 0, text: "A" }] })],
    ["ghi chú khi xem", batch({ marks: [{ at_ms: 100, clip_index: 0, text: "Chậm" }] })],
    ["ghi chú chung", batch({ whole_note: "Nhạc to" })],
  ])("không rỗng khi có %s", (_name, input) => {
    expect(isBatchEmpty(input)).toBe(false);
  });
});

describe("lời gọi API", () => {
  it("reviseBatch gửi POST một lần tới đúng đường dẫn, kèm nội dung đã đổi dạng", async () => {
    api.apiRequest.mockResolvedValue({ batch_id: "b1", job_id: "j1", events: 1 });
    const out = await reviseBatch("t 1", batch({ text_edits: [{ index: 0, text: "A" }] }));
    expect(out.job_id).toBe("j1");
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
    const [url, init] = api.apiRequest.mock.calls[0];
    expect(url).toBe("/api/timelines/t%201/revise-batch");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body).text_edits).toEqual([{ index: 0, text: "A" }]);
  });

  it("getTimelineDiff gọi GET .../diff", async () => {
    api.apiRequest.mockResolvedValue({ timeline_id: "t1", changed: false });
    await getTimelineDiff("t1");
    expect(api.apiRequest).toHaveBeenCalledWith("/api/timelines/t1/diff");
  });

  it("getRevisionJob hỏi việc đang chạy theo mã", async () => {
    api.getJobDetail.mockResolvedValue({ id: "j1", status: "running" });
    await getRevisionJob("j1");
    expect(api.getJobDetail).toHaveBeenCalledWith("j1");
  });
});

describe("reviseErrorText: 402 / 409 / 422 đều ra câu tiếng Việt", () => {
  it("409 và 422 của máy chủ: giữ câu tiếng Việt máy chủ viết", () => {
    expect(reviseErrorText(new ApiError(409, "AI đang sửa kịch bản này theo góp ý trước. Chờ AI sửa xong rồi gửi thêm.", "revision_pending", "revision_pending"))).toBe(
      "AI đang sửa kịch bản này theo góp ý trước. Chờ AI sửa xong rồi gửi thêm."
    );
    expect(reviseErrorText(new ApiError(422, "Chưa có góp ý nào để gửi. Hãy ghi ít nhất một ý.", "batch_empty", "batch_empty"))).toBe(
      "Chưa có góp ý nào để gửi. Hãy ghi ít nhất một ý."
    );
  });

  it("402: câu riêng về lượt dùng AI", () => {
    expect(reviseErrorText(new ApiError(402, "Payment required"))).toBe("Tài khoản AI chưa đủ lượt cho việc này. Hãy thử lại sau.");
  });

  it("câu tiếng Anh hay mã kỹ thuật không lọt ra: dùng câu thay thế theo mã lỗi HTTP", () => {
    expect(reviseErrorText(new ApiError(409, "conflict happened"))).toBe(
      "AI đang sửa kịch bản này theo góp ý trước. Chờ AI sửa xong rồi gửi thêm."
    );
    expect(reviseErrorText(new ApiError(422, "field required"))).toBe("Góp ý chưa gửi được. Hãy kiểm tra lại các góp ý rồi gửi lại.");
    expect(reviseErrorText(new Error("Failed to fetch"))).toBe("Chưa gửi được góp ý. Hãy thử lại.");
  });
});
