import { describe, expect, it } from "vitest";
import { defaultVideoTab, parseVideoTab, videoOpenHref, videoTab, VIDEO_TABS } from "./videoTabs";

describe("videoTabs", () => {
  it("7 tab theo đúng thứ tự: Ý tưởng, Kịch bản chưa dựng, Đang dựng, Chờ duyệt, Cần sửa, Đã xong, Kho", () => {
    expect(VIDEO_TABS.map((tab) => tab.label)).toEqual([
      "Ý tưởng",
      "Kịch bản chưa dựng",
      "Đang dựng",
      "Chờ duyệt",
      "Cần sửa",
      "Đã xong",
      "Kho",
    ]);
  });

  it("mỗi trạng thái về đúng một tab; kịch bản chưa có video về Kịch bản chưa dựng", () => {
    expect(videoTab(null)).toBe("kich-ban");
    expect(videoTab(undefined)).toBe("kich-ban");
    expect(videoTab("queued")).toBe("dang-dung");
    expect(videoTab("editorial_qc")).toBe("dang-dung");
    expect(videoTab("awaiting_human_review")).toBe("cho-duyet");
    expect(videoTab("revision_requested")).toBe("can-sua");
    expect(videoTab("failed")).toBe("can-sua");
    expect(videoTab("approved")).toBe("da-xong");
    expect(videoTab("rejected")).toBe("da-xong");
  });

  it("khoá tab trên đường dẫn: khoá lạ hoặc thiếu là null", () => {
    expect(parseVideoTab("cho-duyet")).toBe("cho-duyet");
    expect(parseVideoTab("y-tuong")).toBe("y-tuong");
    expect(parseVideoTab("kich-ban")).toBe("kich-ban");
    expect(parseVideoTab("kho")).toBe("kho");
    expect(parseVideoTab("xyz")).toBeNull();
    expect(parseVideoTab(null)).toBeNull();
  });

  it("tab mặc định: tab đầu tiên có video trong Kịch bản chưa dựng / Chờ duyệt / Cần sửa, không thì Ý tưởng", () => {
    const counts = (over: Partial<Record<string, number>>) => ({ "kich-ban": 0, "cho-duyet": 0, "can-sua": 0, ...over });
    expect(defaultVideoTab(counts({ "kich-ban": 2, "cho-duyet": 1 }))).toBe("kich-ban");
    expect(defaultVideoTab(counts({ "cho-duyet": 1, "can-sua": 3 }))).toBe("cho-duyet");
    expect(defaultVideoTab(counts({ "can-sua": 3 }))).toBe("can-sua");
    expect(defaultVideoTab(counts({}))).toBe("y-tuong");
  });
});

describe("videoOpenHref: nút Mở của từng tab", () => {
  it("cờ editorV3 bật: Cần sửa mở màn Biên tập ở tab AI báo (hết ngõ cụt)", () => {
    expect(videoOpenHref("can-sua", "tl-1", true)).toBe("/edit?timeline=tl-1&tab=ai-bao");
  });

  it("cờ bật: đang dựng, chờ duyệt, đã xong mở tab Dựng & duyệt; kịch bản chưa dựng và kho mở màn Biên tập", () => {
    for (const tab of ["dang-dung", "cho-duyet", "da-xong"] as const) {
      expect(videoOpenHref(tab, "tl-1", true)).toBe("/edit?timeline=tl-1&tab=dung");
    }
    for (const tab of ["kich-ban", "kho", "y-tuong"] as const) {
      expect(videoOpenHref(tab, "tl-1", true)).toBe("/edit?timeline=tl-1");
    }
  });

  it("cờ tắt: mọi tab giữ đường dẫn cũ", () => {
    for (const tab of VIDEO_TABS.map((item) => item.key)) {
      expect(videoOpenHref(tab, "a b", false)).toBe("/?timeline=a%20b");
    }
  });
});
