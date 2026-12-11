import { describe, expect, it } from "vitest";
import { makeOverlay, makePlacement } from "../editorFixtures";
import { hasOverlayWork, planOverlaySave } from "./overlaySync";

const hook = makeOverlay({ text: "Chả cá ngon", start_ms: 0, end_ms: 2500, style: "hook_primary" });
const body = makeOverlay({ text: "Nóng hổi", start_ms: 3000, end_ms: 5500, style: "body" });
const cta = makeOverlay({ text: "Ghé Vị An", start_ms: 9000, end_ms: 12000, style: "cta" });
const server = [hook, body, cta];

describe("planOverlaySave: so bản đang sửa với bản máy chủ", () => {
  it("không đổi gì thì không có việc", () => {
    const plan = planOverlaySave(server, server.map((overlay) => ({ ...overlay })));
    expect(hasOverlayWork(plan)).toBe(false);
    expect(plan.blank).toBe(false);
  });

  it("đổi nội dung, kiểu chữ, màu nhấn, vị trí của một chữ: một dòng texts, chỉ có trường đã đổi", () => {
    const moved = makePlacement({ x: 0.4, y: 0.6, scale: 1.2, rotation: 10 });
    const local = [hook, { ...body, text: "Nóng hổi vừa ra lò", look: "13", accent: "beige", placement: moved }, cta];
    const plan = planOverlaySave(server, local);
    expect(plan.removals).toEqual([]);
    expect(plan.adds).toEqual([]);
    expect(plan.patches).toEqual([{ index: 1, text: "Nóng hổi vừa ra lò", look: "13", accent: "beige", placement: moved }]);
  });

  it("chữ mở đầu: không gửi nội dung (đi đường /text), vẫn gửi vị trí", () => {
    const placement = makePlacement({ x: 0.5, y: 0.2 });
    const plan = planOverlaySave(server, [{ ...hook, text: "Chữ mở đầu khác", placement }, body, cta]);
    expect(plan.patches).toEqual([{ index: 0, placement }]);
  });

  it("bỏ kiểu chữ / màu nhấn / vị trí đã có thì gửi null (máy chủ hiểu là về mặc định)", () => {
    const withStyle = [hook, { ...body, look: "5", accent: "beige", placement: makePlacement() }, cta];
    const plan = planOverlaySave(withStyle, [hook, { ...body }, cta]);
    expect(plan.patches).toEqual([{ index: 1, look: null, accent: null, placement: null }]);
  });

  it("xoá chữ: remove_text theo chỉ số máy chủ, lớn trước; các dòng texts đếm lại sau khi xoá", () => {
    const plan = planOverlaySave(server, [hook, { ...cta, look: "3" }]);
    expect(plan.removals).toEqual([1]);
    expect(plan.patches).toEqual([{ index: 1, look: "3" }]);
  });

  it("chữ mới: add_text (vai thân, kiểu hiện giữ nguyên), không có dòng texts; chữ mở đầu không bao giờ được thêm", () => {
    const added = makeOverlay({ text: "  Chữ mới  ", start_ms: 6000, end_ms: 8500, style: "body", animation: "pop" });
    const plan = planOverlaySave(server, [...server, added]);
    expect(plan.adds).toEqual([{ op: "add_text", text: "Chữ mới", start_ms: 6000, end_ms: 8500, style: "body", animation: "pop" }]);
    expect(plan.patches).toEqual([]);
    const fakeHook = makeOverlay({ text: "Mở đầu thứ hai", start_ms: 100, end_ms: 900, style: "hook_primary" });
    expect(planOverlaySave(server, [...server, fakeHook]).adds).toEqual([]);
  });

  it("hai chữ cùng giờ cùng vai: ghép theo nội dung trước, nên sửa một chữ không lẫn sang chữ kia", () => {
    const a = makeOverlay({ text: "A", start_ms: 3000, end_ms: 5500, style: "body" });
    const b = makeOverlay({ text: "B", start_ms: 3000, end_ms: 5500, style: "body" });
    const plan = planOverlaySave([hook, a, b], [hook, a, { ...b, text: "B sửa" }]);
    expect(plan.patches).toEqual([{ index: 2, text: "B sửa" }]);
    expect(plan.removals).toEqual([]);
  });

  it("chữ để trống: báo blank (chưa lưu được) nhưng vẫn tính phần còn lại", () => {
    const plan = planOverlaySave(server, [hook, { ...body, text: "   " }, cta]);
    expect(plan.blank).toBe(true);
  });

  it("vị trí gần như nhau (sai số làm tròn) không tính là đã dời", () => {
    const placed = [hook, { ...body, placement: makePlacement({ x: 0.5, y: 0.5, scale: 1, rotation: 0 }) }, cta];
    const local = [hook, { ...body, placement: makePlacement({ x: 0.50004, y: 0.49996, scale: 1, rotation: 0 }) }, cta];
    expect(hasOverlayWork(planOverlaySave(placed, local))).toBe(false);
  });
});

describe("planOverlaySave: kiểu hiện và cụm tô nổi (E-anim)", () => {
  const one = (overlay: Partial<typeof body>) => ({ ...body, ...overlay });

  it("đổi kiểu hiện: gửi animation, không gửi cụm", () => {
    const plan = planOverlaySave(server, [hook, one({ animation: "wave" }), cta]);
    expect(plan.patches).toEqual([{ index: 1, animation: "wave" }]);
  });

  it("chọn Tô nổi cùng cụm: gửi animation và highlight_text", () => {
    const plan = planOverlaySave(server, [hook, one({ animation: "highlight", highlight_text: "hổi" }), cta]);
    expect(plan.patches).toEqual([{ index: 1, animation: "highlight", highlight_text: "hổi" }]);
  });

  it("đổi riêng cụm khi kiểu vẫn là Tô nổi: chỉ gửi highlight_text", () => {
    const was = one({ animation: "highlight", highlight_text: "Nóng" });
    const plan = planOverlaySave([hook, was, cta], [hook, one({ animation: "highlight", highlight_text: "hổi" }), cta]);
    expect(plan.patches).toEqual([{ index: 1, highlight_text: "hổi" }]);
  });

  it("rời Tô nổi sang kiểu khác: chỉ gửi animation (máy chủ tự bỏ cụm)", () => {
    const was = one({ animation: "highlight", highlight_text: "Nóng" });
    const plan = planOverlaySave([hook, was, cta], [hook, one({ animation: "fade" }), cta]);
    expect(plan.patches).toEqual([{ index: 1, animation: "fade" }]);
  });

  it("chưa có animation ở máy chủ và bản sửa là 'none' thì không có việc", () => {
    const plan = planOverlaySave(server, [hook, one({ animation: "none" }), cta]);
    expect(hasOverlayWork(plan)).toBe(false);
  });

  it("sửa chữ làm mất cụm tô nổi cũ: gỡ kiểu hiện ở dòng đi trước rồi gửi chữ mới cùng cụm mới", () => {
    const was = one({ animation: "highlight", highlight_text: "Nóng" });
    const edited = one({ text: "Ngon tuyệt", animation: "highlight", highlight_text: "Ngon" });
    const plan = planOverlaySave([hook, was, cta], [hook, edited, cta]);
    expect(plan.patches).toEqual([
      { index: 1, animation: "none" },
      { index: 1, text: "Ngon tuyệt", animation: "highlight", highlight_text: "Ngon" },
    ]);
  });

  it("sửa chữ mà cụm tô nổi cũ vẫn còn: một dòng, không gỡ kiểu hiện", () => {
    const was = one({ animation: "highlight", highlight_text: "Nóng" });
    const plan = planOverlaySave([hook, was, cta], [hook, one({ text: "Nóng lắm", animation: "highlight", highlight_text: "Nóng" }), cta]);
    expect(plan.patches).toEqual([{ index: 1, text: "Nóng lắm" }]);
  });
});
