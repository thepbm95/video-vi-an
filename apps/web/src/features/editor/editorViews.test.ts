import { describe, expect, it } from "vitest";
import { findBannedWords } from "@/lib/labels";
import { EDITOR_VIEWS, editorHref, parseEditorView } from "./editorViews";

describe("editorViews", () => {
  it("nhận đúng năm màn con, lạ hoặc thiếu là null", () => {
    expect(EDITOR_VIEWS.map((view) => view.value)).toEqual(["canh", "chu", "xem", "ai-bao", "dung"]);
    expect(parseEditorView("ai-bao")).toBe("ai-bao");
    expect(parseEditorView("xem")).toBe("xem");
    expect(parseEditorView("khong-co")).toBeNull();
    expect(parseEditorView(null)).toBeNull();
    expect(parseEditorView("")).toBeNull();
  });

  it("nhãn là tiếng Việt, qua lọc từ cấm", () => {
    for (const view of EDITOR_VIEWS) expect(findBannedWords(view.label)).toEqual([]);
    expect(EDITOR_VIEWS.map((view) => view.label)).toContain("AI báo");
  });

  it("đường dẫn mở video; màn mặc định không thêm tab; mã được mã hoá", () => {
    expect(editorHref("abc")).toBe("/edit?timeline=abc");
    expect(editorHref("abc", "canh")).toBe("/edit?timeline=abc");
    expect(editorHref("abc", "ai-bao")).toBe("/edit?timeline=abc&tab=ai-bao");
    expect(editorHref("a b&c", null)).toBe("/edit?timeline=a%20b%26c");
  });
});
