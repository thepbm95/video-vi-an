import { describe, expect, it } from "vitest";
import { findBannedWords } from "@/lib/labels";
import type { components } from "@/lib/generated";
import { TEXT_ACCENT_OPTIONS, TEXT_LOOK_OPTIONS, revealsFromAnimations, textOptions } from "./textOptions";

type Look = NonNullable<components["schemas"]["TextPatch"]["look"]>;
type Accent = NonNullable<components["schemas"]["TextPatch"]["accent"]>;
type Same<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;

/** Đủ và đúng mã máy chủ nhận (generated.ts): thiếu hoặc thừa một mã thì tsc không biên dịch được. */
const looksCoverGenerated: Same<(typeof TEXT_LOOK_OPTIONS)[number]["id"], Look> = true;
const accentsMatchGenerated: Same<(typeof TEXT_ACCENT_OPTIONS)[number]["id"], Accent> = true;

describe("textOptions: danh sách thật của panel chữ", () => {
  it("32 kiểu chữ, 4 màu nhấn, mã đúng của máy chủ", () => {
    expect(looksCoverGenerated && accentsMatchGenerated).toBe(true);
    expect(TEXT_LOOK_OPTIONS).toHaveLength(32);
    expect(TEXT_ACCENT_OPTIONS.map((option) => option.id)).toEqual(["vi_an_brown", "earth_brown", "earth_orange", "beige"]);
  });

  it("mỗi mục có nhãn tiếng Việt qua lọc từ cấm, mã không trùng, màu nhấn có màu", () => {
    const options = textOptions();
    for (const option of [...options.looks, ...options.accents]) {
      expect(option.label.trim()).not.toBe("");
      expect(findBannedWords(option.label)).toEqual([]);
    }
    expect(new Set(options.looks.map((option) => option.id)).size).toBe(options.looks.length);
    for (const option of options.accents) expect(option.color).toMatch(/^#[0-9A-F]{6}$/);
  });

  it("kiểu hiện để trống khi chưa có danh sách của máy chủ; mỗi lần gọi trả bản sao", () => {
    const first = textOptions();
    expect(first.reveals).toEqual([]);
    first.looks[0].label = "đã sửa";
    expect(textOptions().looks[0].label).not.toBe("đã sửa");
  });

  it("kiểu hiện do nơi gọi đưa vào (danh sách của kiểu video), được sao ra", () => {
    const reveals = [{ id: "none", label: "Hiện ngay" }, { id: "fade", label: "Hiện dần" }];
    const options = textOptions(reveals);
    expect(options.reveals).toEqual(reveals);
    options.reveals[0].label = "đã sửa";
    expect(reveals[0].label).toBe("Hiện ngay");
  });

  it("danh sách máy chủ trả: bỏ mục không nhãn hoặc nhãn lọt từ cấm, không bao giờ lấy mã làm nhãn", () => {
    expect(revealsFromAnimations(null)).toEqual([]);
    expect(
      revealsFromAnimations([
        { id: "none", label: "Hiện ngay" },
        { id: "pop", label: "  " },
        { id: "wave", label: "Nổi sóng" },
        { id: "slam", label: "Timeline chữ" },
      ])
    ).toEqual([
      { id: "none", label: "Hiện ngay" },
      { id: "wave", label: "Nổi sóng" },
    ]);
  });
});
