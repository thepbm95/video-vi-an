import { describe, expect, it } from "vitest";
import { findBannedWords } from "./labels";

describe("từ 'file' không hiện cho người dùng (K3)", () => {
  it("bộ lọc từ cấm bắt 'file' và không bắt 'tệp'", () => {
    expect(findBannedWords("Lưu file vào hệ thống")).toContain("file");
    expect(findBannedWords("Lưu tệp vào hệ thống")).toEqual([]);
    expect(findBannedWords("Có 2 files trùng")).toContain("file");
  });
});
