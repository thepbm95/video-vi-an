import { afterEach, describe, expect, it, vi } from "vitest";

const load = async () => {
  vi.resetModules();
  return (await import("./featureFlags")).featureFlags;
};

describe("featureFlags: nhánh giai đoạn B bật mặc định, \"0\" quay về màn cũ", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("không đặt biến nào: bốn cờ giai đoạn B bật, khói nóng (R1e-web) tắt", async () => {
    expect(await load()).toEqual({ editorBatchRevise: true, createV3: true, editorV3: true, editorBuildV3: true, steamLid: false });
  });

  it.each([
    ["NEXT_PUBLIC_EDITOR_BATCH_REVISE", "editorBatchRevise"],
    ["NEXT_PUBLIC_CREATE_V3", "createV3"],
    ["NEXT_PUBLIC_EDITOR_V3", "editorV3"],
    ["NEXT_PUBLIC_EDITOR_BUILD_V3", "editorBuildV3"],
  ] as const)("%s=0 tắt đúng một cờ (%s)", async (name, key) => {
    vi.stubEnv(name, "0");
    const flags = await load();
    expect(flags[key]).toBe(false);
    expect(Object.values(flags).filter(Boolean)).toHaveLength(3);
  });

  it("giá trị khác (\"1\", rỗng) vẫn là bật", async () => {
    vi.stubEnv("NEXT_PUBLIC_CREATE_V3", "1");
    vi.stubEnv("NEXT_PUBLIC_EDITOR_V3", "");
    const flags = await load();
    expect(flags.createV3).toBe(true);
    expect(flags.editorV3).toBe(true);
  });
});
