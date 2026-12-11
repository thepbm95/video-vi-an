import { describe, expect, it } from "vitest";
import { staffError } from "./staffError";

describe("staffError", () => {
  it("lỗi mạng tiếng Anh không có mã: dùng câu thay thế", () => {
    expect(staffError(new Error("Failed to fetch"), "Không tải được.").text).toBe("Không tải được.");
    expect(staffError(new Error("network"), "Không tải được.").text).toBe("Không tải được.");
    expect(staffError("lỗi", "Không tải được.").text).toBe("Không tải được.");
  });

  it("câu tiếng Việt của máy chủ giữ nguyên", () => {
    expect(staffError(new Error("Kho clip chưa đủ cảnh phù hợp."), "x").text).toBe("Kho clip chưa đủ cảnh phù hợp.");
  });

  it("lỗi có mã đã biết giữ câu theo mã, kèm đường dẫn menu khi thiếu thực đơn", () => {
    const err = Object.assign(new Error("Chưa có thực đơn đã duyệt ... POST /api/brand/menu"), { code: "brand_menu_missing" });
    const message = staffError(err, "x");
    expect(message.menuLink).toBe(true);
    expect(message.text).toMatch(/Menu món/);
  });
});
