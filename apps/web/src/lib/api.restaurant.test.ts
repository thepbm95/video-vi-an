import { afterEach, describe, expect, it, vi } from "vitest";
import { getRestaurantInfo, saveRestaurantInfo, uploadRestaurantMap } from "./api";

const ok = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("Thông tin nhà hàng: lời gọi máy chủ", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("đọc bằng GET, lưu bằng PUT với đúng dữ liệu", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => ok({ saved: false }));
    vi.stubGlobal("fetch", fetchMock);
    await getRestaurantInfo();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/restaurant-info");
    const body = { display_name: "Vị An", branches: [{ name: "CS1", address: "1 Phố Huế" }], hotline: null, invite: null, map_upload_id: null };
    await saveRestaurantInfo(body);
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe("/api/restaurant-info");
    expect(init.method).toBe("PUT");
    expect(JSON.parse(init.body)).toEqual(body);
  });

  it("ảnh bản đồ gửi thẳng tệp với đúng loại", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => ok({ upload_id: "a".repeat(32), size: 3 }, 201));
    vi.stubGlobal("fetch", fetchMock);
    const file = new File(["jpg"], "map.jpg", { type: "image/jpeg" });
    await uploadRestaurantMap(file);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/restaurant-info/map");
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("Content-Type")).toBe("image/jpeg");
    expect(init.body).toBe(file);
  });
});
