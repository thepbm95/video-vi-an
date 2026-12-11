import { describe, expect, it } from "vitest";
import { optionsFixture, SOFT_IDS } from "./transitionFixtures";
import { adviceFor, predictSoftened, rulesFromFormat, strongIndexes, strongOf, usedStrong } from "./transitionRules";

const { transitions: options } = optionsFixture();
const strong = strongOf(options);

describe("strongOf: mạnh hay nhẹ do server báo", () => {
  it("lấy cờ strong của từng mục; mã lạ coi là mạnh như luật nhà", () => {
    for (const id of SOFT_IDS) expect(strong(id)).toBe(false);
    expect(strong("spin")).toBe(true);
    expect(strong("kieu_la")).toBe(true);
  });
});

describe("đếm chuyển cảnh mạnh", () => {
  it("không tính chuyển cảnh của cảnh cuối (luôn là cắt)", () => {
    const list = ["dissolve", "zoom", "whip", "spin"];
    expect(strongIndexes(list, strong)).toEqual([1, 2]);
    expect(usedStrong(list, strong)).toBe(2);
  });
});

describe("predictSoftened: giữ cái vừa chọn, hạ cái xa nhất (như server)", () => {
  it("đổi cảnh 1 thành mạnh khi đã đủ 2: hạ cảnh xa nhất", () => {
    const list = ["slide", "cut", "zoom", "cut", "cut"];
    expect(predictSoftened(list, 3, "whip", strong, 2)).toEqual([0]);
  });

  it("cách đều thì hạ cảnh đứng sau", () => {
    const list = ["cut", "zoom", "cut", "whip", "cut"];
    expect(predictSoftened(list, 2, "spin", strong, 2)).toEqual([3]);
  });

  it("chưa quá giới hạn thì không hạ ai", () => {
    expect(predictSoftened(["cut", "zoom", "cut", "cut"], 0, "spin", strong, 2)).toEqual([]);
  });

  it("đổi mạnh thành mạnh khác không làm tăng số đếm", () => {
    expect(predictSoftened(["dissolve", "zoom", "whip", "cut"], 1, "spin", strong, 2)).toEqual([]);
  });

  it("chọn chuyển cảnh nhẹ thì không hạ ai", () => {
    expect(predictSoftened(["dissolve", "zoom", "whip", "cut"], 1, "dissolve", strong, 2)).toEqual([]);
  });

  it("cảnh cuối không có chuyển cảnh để đổi", () => {
    expect(predictSoftened(["cut", "zoom", "whip", "cut"], 3, "spin", strong, 2)).toEqual([]);
  });
});

describe("adviceFor: số đếm và cảnh báo hoán đổi", () => {
  const list = ["dissolve", "zoom", "whip", "cut"];

  it("đếm theo hiện tại, không theo mục đang chọn", () => {
    expect(adviceFor({ transitions: list, index: 0, draft: "spin", strong, max: 2 })).toMatchObject({ used: 2, max: 2, atLimit: true, swap: [2] });
  });

  it("đang đủ 2 mà cái này đang nhẹ: báo 'đổi cái này sẽ thay cái khác'", () => {
    expect(adviceFor({ transitions: list, index: 0, draft: "dissolve", strong, max: 2 })).toMatchObject({ replacesAnother: true, swap: [] });
  });

  it("cái đang dùng đã là mạnh thì không báo thay cái khác", () => {
    expect(adviceFor({ transitions: list, index: 1, draft: "spin", strong, max: 2 })).toMatchObject({ replacesAnother: false, swap: [] });
  });

  it("chưa đủ 2 thì thoải mái", () => {
    expect(adviceFor({ transitions: ["cut", "zoom", "cut", "cut"], index: 0, draft: "spin", strong, max: 2 })).toMatchObject({ used: 1, atLimit: false, replacesAnother: false, swap: [] });
  });
});

describe("rulesFromFormat: luật của máy chủ thành luật của màn biên tập (U13)", () => {
  it("chuyển cảnh nhẹ = mục không mạnh; số mạnh tối đa lấy nguyên từ máy chủ", () => {
    const data = optionsFixture({ max_strong: 3 });
    const rules = rulesFromFormat(data);
    expect([...rules.softTransitions].sort()).toEqual([...SOFT_IDS].sort());
    expect(rules.maxStrong).toBe(3);
  });

  it("danh sách rỗng thì không có chuyển cảnh nhẹ nào (không tự thêm)", () => {
    expect(rulesFromFormat({ max_strong: 2, transitions: [] })).toEqual({ softTransitions: [], maxStrong: 2 });
  });
});
