import { describe, expect, it } from "vitest";
import { fold } from "./foldText";

describe("fold: bỏ dấu để so sánh", () => {
  it("bỏ dấu, đ thành d, chữ thường", () => {
    expect(fold("Bún Chả Hà Nội")).toBe("bun cha ha noi");
    expect(fold("Đồ nướng")).toBe("do nuong");
    expect(fold("CƠM TẤM")).toBe("com tam");
  });
  it("hoạt động với chữ viết ở dạng tổ hợp dấu", () => {
    expect(fold("Bún")).toBe("bun");
  });
  it("chuỗi rỗng giữ nguyên", () => {
    expect(fold("")).toBe("");
  });
});
