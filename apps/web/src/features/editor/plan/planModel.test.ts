import { describe, expect, it } from "vitest";
import type { StoryboardOut } from "@/lib/api";
import { asTimelineDetail, makeEditorTimeline } from "../editorFixtures";
import { currentFontPack, fontOptions, plannedAccent, plannedFontPack, plannedLook, planSuggestions } from "./planModel";

const shot = (index: number, suggestions: object[] = []) => ({ index, suggestions }) as unknown as StoryboardOut["shots"][number];
const board = (shots: StoryboardOut["shots"], visual_plan: StoryboardOut["visual_plan"] = null) => ({ shots, visual_plan }) as unknown as StoryboardOut;

describe("planModel: bộ chữ", () => {
  it("video không có font_pack dùng bộ Vị An; mã lạ cũng vậy", () => {
    const detail = asTimelineDetail(makeEditorTimeline());
    expect(currentFontPack({ data: { ...detail.data, font_pack: null } })).toBe("vi_an");
    expect(currentFontPack({ data: { ...detail.data, font_pack: "p9z" } })).toBe("vi_an");
    expect(currentFontPack({ data: {} })).toBe("vi_an");
    expect(currentFontPack({ data: { font_pack: "p3" } })).toBe("p3");
  });

  it("danh sách chọn có đủ 10 bộ, bộ quán đứng đầu và ghi là mặc định", () => {
    const options = fontOptions();
    expect(options.map((option) => option.code)).toEqual(["vi_an", "p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8", "p9"]);
    expect(options[0].label).toBe("Bộ chữ Vị An (mặc định quán)");
    expect(options[1].label).toBe("Sang trọng ấm cúng");
  });

  it("kế hoạch của AI: chỉ nhận mã đúng, thiếu thì null", () => {
    expect(plannedFontPack(null)).toBeNull();
    expect(plannedFontPack(board([], { font_pack: "p5", text_look: "13", accent: "beige" }))).toBe("p5");
    expect(plannedFontPack(board([], { font_pack: "zzz" }))).toBeNull();
    expect(plannedLook(board([], { text_look: "13" }))).toBe("Chữ đóng dấu");
    expect(plannedLook(board([], { text_look: "x" }))).toBeNull();
    expect(plannedAccent(board([], { accent: "beige" }))).toEqual({ label: "Be", color: "#DFC5AB" });
    expect(plannedAccent(board([], null))).toBeNull();
  });
});

describe("planModel: gợi ý 3D / Flow", () => {
  it("lấy gợi ý của mọi cảnh theo thứ tự, 3D có tên tiếng Việt, Flow giữ lời AI", () => {
    const items = planSuggestions(
      board([
        shot(0, [{ kind: "flow", value: "Biển hiệu bừng sáng", reason: "Mở đầu", used: false }]),
        shot(1),
        shot(2, [
          { kind: "threejs", value: "sparks2", reason: "Nhịp đảo chảo", used: true },
          { kind: "threejs", value: "khong-co", reason: "", used: false },
        ]),
      ])
    );
    expect(items.map((item) => [item.key, item.number, item.kind, item.label, item.used])).toEqual([
      ["0-0", 1, "flow", "Biển hiệu bừng sáng", false],
      ["2-0", 3, "threejs", "Tia lửa theo nhịp đảo", true],
      ["2-1", 3, "threejs", "Hiệu ứng 3D", false],
    ]);
    expect(items[1].shotIndex).toBe(2);
    expect(items[1].position).toBe(0);
  });

  it("không có bảng thì không có gợi ý", () => {
    expect(planSuggestions(null)).toEqual([]);
  });
});
