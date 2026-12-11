import { afterEach, describe, expect, it, vi } from "vitest";
import {
  clearClipDish,
  clearSceneDish,
  confirmClipDish,
  confirmClipScenes,
  confirmSceneDish,
  getDishClipDetail,
  getDishClips,
  getDishLabelSummary,
} from "./api";

const ok = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

describe("Xác nhận món: lời gọi máy chủ", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("đọc tóm tắt, danh sách (lọc, tìm, phân trang) và chi tiết từng cảnh", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => ok({}));
    vi.stubGlobal("fetch", fetchMock);
    await getDishLabelSummary();
    await getDishClips({ status: "todo", q: "bun", limit: 25, offset: 25 });
    await getDishClips();
    await getDishClipDetail("src-1");
    const urls = fetchMock.mock.calls.map((c) => c[0]);
    expect(urls[0]).toBe("/api/dish-labels/summary");
    expect(urls[1]).toBe("/api/dish-labels/clips?status=todo&q=bun&limit=25&offset=25");
    expect(urls[2]).toBe("/api/dish-labels/clips");
    expect(urls[3]).toBe("/api/dish-labels/clips/src-1");
  });

  it("xác nhận cả clip, từng cảnh và cả lô cảnh bằng PUT; bỏ xác nhận bằng DELETE", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => ok({}));
    vi.stubGlobal("fetch", fetchMock);
    await confirmClipDish("src-1", { dishes: ["Bún chả"], no_dish: false, override_text: false });
    await confirmSceneDish("sc-1", { dishes: [], no_dish: true, override_text: false });
    await confirmClipScenes("src-1", {
      items: [{ scene_id: "sc-1", dishes: ["Bún chả"], no_dish: false }],
      override_text: true,
    });
    await clearClipDish("src-1");
    await clearSceneDish("sc-1");
    const calls = fetchMock.mock.calls;
    expect([calls[0][0], calls[0][1].method]).toEqual(["/api/dish-labels/clips/src-1", "PUT"]);
    expect(JSON.parse(calls[0][1].body)).toEqual({ dishes: ["Bún chả"], no_dish: false, override_text: false });
    expect([calls[1][0], calls[1][1].method]).toEqual(["/api/dish-labels/scenes/sc-1", "PUT"]);
    expect([calls[2][0], calls[2][1].method]).toEqual(["/api/dish-labels/clips/src-1/scenes", "PUT"]);
    expect(JSON.parse(calls[2][1].body).override_text).toBe(true);
    expect([calls[3][0], calls[3][1].method]).toEqual(["/api/dish-labels/clips/src-1", "DELETE"]);
    expect([calls[4][0], calls[4][1].method]).toEqual(["/api/dish-labels/scenes/sc-1", "DELETE"]);
  });
});
