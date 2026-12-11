import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { asTimelineDetail, makeEditorTimeline, makeOverlay, makePlacement } from "../editorFixtures";
import { getFormatAnimations, MissingUpdatedAt, saveOverlays } from "./overlayApi";
import { readEditorOverlays } from "./textModel";
import { findBannedWords, friendlyError, TECHNICAL_CODE } from "@/lib/labels";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, apiRequest: vi.fn() };
});

const detail = (overlays = readEditorOverlays(makeEditorTimeline()), updated = "2026-12-10T03:00:00Z") => {
  const base = makeEditorTimeline();
  base.data.tracks.text = overlays;
  return asTimelineDetail({ ...base, updated_at: updated });
};

const calls = () => vi.mocked(api.apiRequest).mock.calls.map(([path, init]) => ({ path, body: JSON.parse(String((init as RequestInit).body)) }));

describe("saveOverlays: lưu chữ bằng API thật", () => {
  beforeEach(() => vi.mocked(api.apiRequest).mockReset());

  it("không đổi gì thì không gọi gì", async () => {
    const start = detail();
    const out = await saveOverlays(start.id, start, readEditorOverlays(start));
    expect(api.apiRequest).not.toHaveBeenCalled();
    expect(out.detail).toBe(start);
  });

  it("đổi chữ có sẵn: một lần PATCH /overlays kèm updated_at, trả bản máy chủ và cảnh báo", async () => {
    const start = detail();
    const local = readEditorOverlays(start).map((overlay, index) => (index === 1 ? { ...overlay, look: "13", placement: makePlacement({ x: 0.4 }) } : overlay));
    const saved = detail(local, "2026-12-10T03:05:00Z");
    vi.mocked(api.apiRequest).mockResolvedValueOnce({ timeline: saved, warnings: ["Chữ gần mép khung."], events: 1, event_ids: [], invalidated_renders: [] });
    const out = await saveOverlays(start.id, start, local);
    expect(calls()).toHaveLength(1);
    expect(calls()[0].path).toBe(`/api/timelines/${start.id}/overlays`);
    expect(calls()[0].body).toEqual({ updated_at: "2026-12-10T03:00:00Z", texts: [{ index: 1, look: "13", placement: makePlacement({ x: 0.4 }) }] });
    expect(out.detail).toBe(saved);
    expect(out.warnings).toEqual(["Chữ gần mép khung."]);
  });

  it("xoá rồi thêm một lần /edit; sau đó chữ mới nhận vị trí qua /overlays theo chỉ số của bản máy chủ vừa trả", async () => {
    const start = detail();
    const server = readEditorOverlays(start);
    const fresh = makeOverlay({ text: "Chữ mới", start_ms: 6000, end_ms: 8500, style: "body", placement: makePlacement({ x: 0.3, y: 0.5 }) });
    const local = [...server.filter((_, index) => index !== 1), fresh];
    const afterEdit = detail([...server.filter((_, index) => index !== 1), { ...fresh, placement: undefined }], "2026-12-10T03:06:00Z");
    vi.mocked(api.apiRequest)
      .mockResolvedValueOnce({ timeline: afterEdit, fixes: [], event_ids: [], events: 2, claim_changes: [], invalidated_renders: [] })
      .mockResolvedValueOnce({ timeline: afterEdit, warnings: [], events: 1, event_ids: [], invalidated_renders: [] });
    await saveOverlays(start.id, start, local);
    const sent = calls();
    expect(sent[0].path).toBe(`/api/timelines/${start.id}/edit`);
    expect(sent[0].body.ops.map((op: { op: string }) => op.op)).toEqual(["remove_text", "add_text"]);
    expect(sent[0].body.ops[0]).toEqual({ op: "remove_text", text_index: 1 });
    expect(sent[1].path).toBe(`/api/timelines/${start.id}/overlays`);
    expect(sent[1].body.updated_at).toBe("2026-12-10T03:06:00Z");
    expect(sent[1].body.texts).toEqual([{ index: server.length - 1, placement: makePlacement({ x: 0.3, y: 0.5 }) }]);
  });

  it("máy chủ từ chối: lỗi được ném nguyên và không gọi tiếp", async () => {
    const start = detail();
    const local = readEditorOverlays(start).map((overlay, index) => (index === 1 ? { ...overlay, look: "13" } : overlay));
    vi.mocked(api.apiRequest).mockRejectedValueOnce(new Error("text_safe_zone"));
    await expect(saveOverlays(start.id, start, local)).rejects.toThrow("text_safe_zone");
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
  });

  it("bản chưa có updated_at thì không gửi PATCH /overlays", async () => {
    const start = { ...detail(), updated_at: null };
    const local = readEditorOverlays(start).map((overlay, index) => (index === 1 ? { ...overlay, look: "13" } : overlay));
    await expect(saveOverlays(start.id, start, local)).rejects.toBeInstanceOf(MissingUpdatedAt);
    expect(api.apiRequest).not.toHaveBeenCalled();
  });

  it("thiếu mốc sửa: thông báo là tiếng Việt, không có từ cấm hay mã kỹ thuật, và hiện nguyên văn", () => {
    const err = new MissingUpdatedAt();
    expect(findBannedWords(err.message)).toEqual([]);
    expect(err.message).not.toMatch(TECHNICAL_CODE);
    expect(err.message).toMatch(/[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i);
    expect(friendlyError(err, "dự phòng").text).toBe(err.message);
  });
});

describe("getFormatAnimations: kiểu hiện theo kiểu video", () => {
  beforeEach(() => vi.mocked(api.apiRequest).mockReset());

  it("gọi GET /api/formats/{id}/animations và trả danh sách của máy chủ", async () => {
    const out = { format: "story", name: "Kể chuyện", animations: [{ id: "none", label: "Hiện ngay" }, { id: "fade", label: "Hiện dần" }] };
    vi.mocked(api.apiRequest).mockResolvedValueOnce(out);
    await expect(getFormatAnimations("story")).resolves.toBe(out);
    expect(vi.mocked(api.apiRequest).mock.calls[0][0]).toBe("/api/formats/story/animations");
  });

  it("mã kiểu video được mã hoá trong đường dẫn", async () => {
    vi.mocked(api.apiRequest).mockResolvedValueOnce({ format: "a/b", name: "", animations: [] });
    await getFormatAnimations("a/b");
    expect(vi.mocked(api.apiRequest).mock.calls[0][0]).toBe("/api/formats/a%2Fb/animations");
  });
});
