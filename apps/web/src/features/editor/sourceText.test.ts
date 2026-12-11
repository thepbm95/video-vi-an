import { describe, expect, it } from "vitest";
import { makeEditorTimeline, makeEditorTimelineWithSourceText, SOURCE_TEXT_CLIP_INDEX, withSourceText } from "./editorFixtures";
import { clipsWithSourceText, hasSourceText } from "./sourceText";

describe("sourceText: cảnh mà clip gốc có sẵn chữ", () => {
  it("bản kịch bản thường không cảnh nào có chữ gốc", () => {
    expect(clipsWithSourceText(makeEditorTimeline())).toEqual([]);
  });

  it("đọc đúng cờ has_source_text của fixture", () => {
    const detail = makeEditorTimelineWithSourceText();
    expect(clipsWithSourceText(detail)).toEqual([SOURCE_TEXT_CLIP_INDEX]);
    expect(hasSourceText(detail.lineage.clips[SOURCE_TEXT_CLIP_INDEX])).toBe(true);
    expect(hasSourceText(detail.lineage.clips[0])).toBe(false);
  });

  it("withSourceText không sửa bản vào", () => {
    const base = makeEditorTimeline();
    const marked = withSourceText(base, [0, 2]);
    expect(clipsWithSourceText(base)).toEqual([]);
    expect(clipsWithSourceText(marked)).toEqual([0, 2]);
  });

  it("chỉ tin giá trị đúng true; cảnh không có thông tin cảnh thì không có chữ gốc", () => {
    const base = makeEditorTimeline();
    const odd = { ...base.lineage.clips[0], scene: { ...base.lineage.clips[0].scene!, has_source_text: "true" } } as unknown as typeof base.lineage.clips[number];
    expect(hasSourceText(odd)).toBe(false);
    expect(hasSourceText({ ...base.lineage.clips[0], scene: null })).toBe(false);
  });
});
