import { describe, expect, it } from "vitest";
import { findBannedWords } from "@/lib/labels";
import { makeOverlay, makePlacement } from "../editorFixtures";
import type { EditorTextOverlay } from "../editorFixtures.types";
import {
  HOOK_MOVED_NOTE,
  phraseAfterClick,
  phraseSpan,
  phraseWords,
  NEW_TEXT,
  compactOverlay,
  createTextState,
  hasChanges,
  hookIndex,
  hookMovedNote,
  hookNeedsSave,
  newOverlayRange,
  placementOf,
  readEditorOverlays,
  revealOptionsFromLabels,
  stageIdOf,
  stageItems,
  stageItemIndex,
  isOverlayVisible,
  visibleOverlayIndexes,
  textReducer,
  blankIndexes,
  toOverlaysPayload,
} from "./textModel";

const hook = (extra: Partial<EditorTextOverlay> = {}) =>
  makeOverlay({ text: "Món ngon chờ bạn", style: "hook_primary", position: "top", animation: "pop", ...extra });
const body = (extra: Partial<EditorTextOverlay> = {}) =>
  makeOverlay({ text: "Nóng hổi từng thìa", start_ms: 3200, end_ms: 6000, style: "body", position: "bottom", ...extra });
const cta = (extra: Partial<EditorTextOverlay> = {}) =>
  makeOverlay({ text: "Ghé quán nhé", start_ms: 9500, end_ms: 12000, style: "cta", position: "middle", ...extra });

const start = () => createTextState([hook(), body(), cta()]);

describe("placementOf: chữ cũ không có placement lấy điểm xuất phát từ vị trí cũ", () => {
  it("x giữa khung, y theo POSITION_ANCHORS của backend (300, 960, 1340 trên 1920)", () => {
    expect(placementOf(hook({ position: "top" }))).toEqual({ x: 0.5, y: 0.156, scale: 1, rotation: 0 });
    expect(placementOf(cta({ position: "middle" }))).toEqual({ x: 0.5, y: 0.5, scale: 1, rotation: 0 });
    expect(placementOf(body({ position: "bottom" }))).toEqual({ x: 0.5, y: 0.698, scale: 1, rotation: 0 });
  });

  it("không có vị trí thì theo mặc định của vai chữ (mở đầu trên, thân dưới, lời kêu gọi 1400)", () => {
    expect(placementOf(hook({ position: null })).y).toBe(0.156);
    expect(placementOf(body({ position: undefined })).y).toBe(0.698);
    expect(placementOf(cta({ position: null })).y).toBe(0.729);
  });

  it("đã có placement thì dùng đúng placement đó (kẹp vào giới hạn)", () => {
    const placement = makePlacement({ x: 0.2, y: 0.3, scale: 1.4, rotation: -8 });
    expect(placementOf(body({ placement }))).toEqual(placement);
    expect(placementOf(body({ placement: makePlacement({ rotation: 90, scale: 9 }) }))).toMatchObject({ rotation: 30, scale: 2 });
  });
});

describe("textReducer", () => {
  it("không sửa mảng đầu vào và chưa chọn chữ nào", () => {
    const input = [hook(), body()];
    const before = JSON.stringify(input);
    const state = createTextState(input);
    textReducer(state, { type: "setText", index: 0, text: "Khác" });
    expect(JSON.stringify(input)).toBe(before);
    expect(state.selected).toBeNull();
  });

  it("chọn chữ hợp lệ; chỉ số sai thì giữ nguyên trạng thái", () => {
    const state = start();
    expect(textReducer(state, { type: "select", index: 1 }).selected).toBe(1);
    expect(textReducer(state, { type: "select", index: 9 })).toBe(state);
    expect(textReducer(textReducer(state, { type: "select", index: 1 }), { type: "select", index: null }).selected).toBeNull();
  });

  it("gõ chữ chỉ đổi chữ: chữ cũ vẫn chưa có placement", () => {
    const next = textReducer(start(), { type: "setText", index: 1, text: "Nóng hổi, thơm lừng" });
    expect(next.overlays[1].text).toBe("Nóng hổi, thơm lừng");
    expect(next.overlays[1].placement).toBeUndefined();
    expect(next.original[1].text).toBe("Nóng hổi từng thìa");
  });

  it("kéo lần đầu mới ghi placement (đã kẹp giới hạn)", () => {
    const next = textReducer(start(), { type: "setPlacement", index: 1, placement: makePlacement({ x: 1.4, y: 0.4, scale: 1, rotation: 50 }) });
    expect(next.overlays[1].placement).toEqual({ x: 1, y: 0.4, scale: 1, rotation: 30 });
  });

  it("đổi cỡ hoặc góc xoay của chữ cũ bắt đầu từ điểm xuất phát cũ rồi mới ghi placement", () => {
    const scaled = textReducer(start(), { type: "patchPlacement", index: 1, patch: { scale: 1.5 } });
    expect(scaled.overlays[1].placement).toEqual({ x: 0.5, y: 0.698, scale: 1.5, rotation: 0 });
    const turned = textReducer(scaled, { type: "patchPlacement", index: 1, patch: { rotation: -12 } });
    expect(turned.overlays[1].placement).toEqual({ x: 0.5, y: 0.698, scale: 1.5, rotation: -12 });
    const clamped = textReducer(start(), { type: "patchPlacement", index: 0, patch: { scale: 5, rotation: 99 } });
    expect(clamped.overlays[0].placement).toMatchObject({ scale: 2, rotation: 30 });
  });

  it("về chỗ cũ: bỏ placement, giữ phần còn lại", () => {
    const moved = textReducer(start(), { type: "patchPlacement", index: 1, patch: { scale: 1.5 } });
    const back = textReducer(moved, { type: "clearPlacement", index: 1 });
    expect("placement" in back.overlays[1]).toBe(false);
    expect(back.overlays[1].text).toBe("Nóng hổi từng thìa");
    expect(textReducer(start(), { type: "clearPlacement", index: 1 })).toEqual(start());
  });

  it("đặt kiểu chữ, màu nhấn; null là bỏ chọn", () => {
    let state = textReducer(start(), { type: "setLook", index: 1, look: "13" });
    state = textReducer(state, { type: "setAccent", index: 1, accent: "mau_a" });
    expect(state.overlays[1]).toMatchObject({ look: "13", accent: "mau_a" });
    state = textReducer(state, { type: "setLook", index: 1, look: null });
    state = textReducer(state, { type: "setAccent", index: 1, accent: null });
    expect(state.overlays[1].look).toBeNull();
    expect(state.overlays[1].accent).toBeNull();
  });

  it("đổi kiểu hiện; 'tô nổi' luôn kèm cụm từ có thật trong chữ, đổi đi thì bỏ cụm đó", () => {
    let state = textReducer(start(), { type: "setAnimation", index: 1, animation: "highlight" });
    expect(state.overlays[1].animation).toBe("highlight");
    expect(state.overlays[1].highlight_text).toBe("Nóng");
    state = textReducer(state, { type: "setText", index: 1, text: "Thơm lừng quá" });
    expect(state.overlays[1].highlight_text).toBe("Thơm");
    state = textReducer(state, { type: "setAnimation", index: 1, animation: "fade" });
    expect("highlight_text" in state.overlays[1]).toBe(false);
  });

  it("thêm chữ: nối vào cuối, đang chọn, có placement giữa khung và đủ thời gian", () => {
    const next = textReducer(start(), { type: "add", startMs: 1000, endMs: 3500 });
    expect(next.overlays).toHaveLength(4);
    expect(next.selected).toBe(3);
    expect(next.overlays[3]).toMatchObject({
      text: NEW_TEXT, start_ms: 1000, end_ms: 3500, style: "body", placement: { x: 0.5, y: 0.5, scale: 1, rotation: 0 },
    });
    expect(findBannedWords(NEW_TEXT)).toEqual([]);
  });

  it("xoá chữ: chọn lại đúng chữ, KHÔNG xoá được chữ mở đầu", () => {
    const state = textReducer(start(), { type: "select", index: 2 });
    const removed = textReducer(state, { type: "remove", index: 1 });
    expect(removed.overlays.map((o) => o.style)).toEqual(["hook_primary", "cta"]);
    expect(removed.selected).toBe(1);
    expect(textReducer(removed, { type: "remove", index: 1 }).selected).toBeNull();
    expect(textReducer(state, { type: "remove", index: 0 })).toBe(state);
    expect(textReducer(state, { type: "remove", index: 7 })).toBe(state);
  });

  it("máy chủ lưu xong chữ mở đầu: chữ và mốc so sánh theo máy chủ, giữ nguyên vị trí/kiểu người dùng vừa chỉnh", () => {
    let state = textReducer(start(), { type: "setText", index: 0, text: "Bí quyết 12 tiếng" });
    state = textReducer(state, { type: "patchPlacement", index: 0, patch: { rotation: -5 } });
    expect(hookNeedsSave(state)).toBe(true);
    state = textReducer(state, { type: "hookSaved", text: "Bí quyết 12 tiếng", server: hook({ text: "Bí quyết 12 tiếng" }) });
    expect(hookNeedsSave(state)).toBe(false);
    expect(state.original[0].text).toBe("Bí quyết 12 tiếng");
    expect(state.overlays[0].placement).toMatchObject({ rotation: -5 });
    expect(state.original[0].placement).toBeUndefined();
  });

  it("máy chủ không trả lại chữ thì chỉ cập nhật chữ", () => {
    const state = textReducer(
      textReducer(start(), { type: "setText", index: 0, text: "Mới" }),
      { type: "hookSaved", text: "Mới", server: null }
    );
    expect(hookNeedsSave(state)).toBe(false);
    expect(state.original[0].text).toBe("Mới");
  });
});

describe("đọc và ghi", () => {
  it("hasChanges thấy sửa chữ, thêm, xoá và quay về như cũ thì hết thay đổi", () => {
    const state = start();
    expect(hasChanges(state)).toBe(false);
    const edited = textReducer(state, { type: "setText", index: 1, text: "Khác" });
    expect(hasChanges(edited)).toBe(true);
    expect(hasChanges(textReducer(edited, { type: "setText", index: 1, text: "Nóng hổi từng thìa" }))).toBe(false);
    expect(hasChanges(textReducer(state, { type: "add", startMs: 0, endMs: 1000 }))).toBe(true);
    expect(hasChanges(textReducer(state, { type: "remove", index: 1 }))).toBe(true);
  });

  it("chữ để trống bị đánh dấu", () => {
    const state = textReducer(start(), { type: "setText", index: 1, text: "   " });
    expect(blankIndexes(state)).toEqual([1]);
    expect(blankIndexes(start())).toEqual([]);
  });

  it("compactOverlay bỏ khoá mới khi rỗng (giữ nguyên dạng JSON cũ)", () => {
    expect(compactOverlay(body({ placement: null, look: null, accent: null }))).toEqual(body());
    expect(Object.keys(compactOverlay(body({ placement: null, look: undefined })))).not.toContain("placement");
    const full = compactOverlay(body({ placement: makePlacement(), look: "5", accent: "a" }));
    expect(full).toMatchObject({ look: "5", accent: "a", placement: makePlacement() });
  });

  it("toOverlaysPayload: danh sách chữ đã nén, đúng thứ tự", () => {
    const state = textReducer(start(), { type: "setLook", index: 1, look: null });
    const payload = toOverlaysPayload(state);
    expect(payload).toHaveLength(3);
    expect(payload[1]).not.toHaveProperty("look");
  });

  it("readEditorOverlays đọc an toàn từ dữ liệu không có kiểu", () => {
    expect(readEditorOverlays({ data: null })).toEqual([]);
    expect(readEditorOverlays({ data: { tracks: { text: "x" } } })).toEqual([]);
    const read = readEditorOverlays({
      data: {
        tracks: {
          text: [
            { text: "A", start_ms: 0, end_ms: 1000, style: "hook_primary", placement: { x: 0.1, y: 0.2, scale: 1, rotation: 0 }, look: "3", accent: null },
            { text: 5, start_ms: 0, end_ms: 1000, style: "body" },
            { text: "B", start_ms: 0, end_ms: 1000, style: "lạ" },
            { text: "C", start_ms: 1000, end_ms: 2000, style: "cta", placement: { x: "a" } },
          ],
        },
      },
    });
    expect(read.map((o) => o.text)).toEqual(["A", "C"]);
    expect(read[0]).toMatchObject({ look: "3", placement: { x: 0.1, y: 0.2, scale: 1, rotation: 0 } });
    expect(read[1].placement).toBeUndefined();
  });

  it("hookIndex theo luật của máy chủ: vai hook_primary bắt đầu ở 0 ms", () => {
    expect(hookIndex([body(), hook()])).toBe(1);
    expect(hookIndex([body(), hook({ start_ms: 500 })])).toBe(-1);
  });
});

describe("sân khấu", () => {
  it("stageItems: mã ổn định, chữ, điểm xuất phát theo vị trí cũ", () => {
    const items = stageItems(start());
    expect(items.map((item) => item.id)).toEqual([stageIdOf(0), stageIdOf(1), stageIdOf(2)]);
    expect(items[1]).toMatchObject({ kind: "text", label: "Nóng hổi từng thìa", placement: { x: 0.5, y: 0.698 } });
    expect(stageItemIndex(stageIdOf(2))).toBe(2);
    expect(stageItemIndex("xyz")).toBeNull();
  });

  it("chữ trống vẫn có nhãn để bấm được", () => {
    const state = textReducer(start(), { type: "setText", index: 1, text: "" });
    expect(stageItems(state)[1].label.length).toBeGreaterThan(0);
  });

  it("dòng nhắc chữ mở đầu: chỉ khi chữ mở đầu đã có placement", () => {
    expect(hookMovedNote(hook())).toBeNull();
    expect(hookMovedNote(hook({ placement: makePlacement() }))).toBe(HOOK_MOVED_NOTE);
    expect(hookMovedNote(body({ placement: makePlacement() }))).toBeNull();
    expect(HOOK_MOVED_NOTE).toBe("Chữ đã dời chỗ nên dùng kiểu bật lên");
    expect(findBannedWords(HOOK_MOVED_NOTE)).toEqual([]);
  });

  it("newOverlayRange: bắt đầu tại mốc hiện tại, dài 2,5 giây, không vượt hết video", () => {
    expect(newOverlayRange(1000, 12000)).toEqual({ startMs: 1000, endMs: 3500 });
    expect(newOverlayRange(11500, 12000)).toEqual({ startMs: 11000, endMs: 12000 });
    expect(newOverlayRange(-5, 12000)).toEqual({ startMs: 0, endMs: 2500 });
    const tiny = newOverlayRange(0, 400);
    expect(tiny.endMs).toBeGreaterThan(tiny.startMs);
  });
});

describe("danh sách kiểu hiện lấy từ bảng nhãn", () => {
  it("revealOptionsFromLabels: 'hiện ngay' rồi đúng các khoá của bảng đã đưa vào", () => {
    const options = revealOptionsFromLabels({ pop: "Bật lên", fade: "Hiện dần" });
    expect(options).toEqual([
      { id: "none", label: "Hiện ngay" },
      { id: "pop", label: "Bật lên" },
      { id: "fade", label: "Hiện dần" },
    ]);
  });
});

describe("visibleOverlayIndexes: sân khấu chỉ hiện chữ đang hiện", () => {
  const overlays = [hook(), body(), cta()]; // 0–2500, 3200–6000, 9500–12000

  it("không có mốc và không có cảnh đang chọn: hiện hết (như trước)", () => {
    expect(visibleOverlayIndexes(overlays, {})).toBeNull();
    expect(isOverlayVisible(overlays, {}, 1)).toBe(true);
  });

  it("có mốc xem: chỉ chữ có start_ms <= mốc < end_ms", () => {
    expect(visibleOverlayIndexes(overlays, { currentMs: 0 })).toEqual([0]);
    expect(visibleOverlayIndexes(overlays, { currentMs: 2499 })).toEqual([0]);
    expect(visibleOverlayIndexes(overlays, { currentMs: 2500 })).toEqual([]);
    expect(visibleOverlayIndexes(overlays, { currentMs: 4000 })).toEqual([1]);
    expect(visibleOverlayIndexes(overlays, { currentMs: 9500 })).toEqual([2]);
  });

  it("hai chữ cùng giờ thì cùng hiện", () => {
    const two = [body({ start_ms: 1000, end_ms: 3000 }), cta({ start_ms: 2000, end_ms: 4000 })];
    expect(visibleOverlayIndexes(two, { currentMs: 2500 })).toEqual([0, 1]);
  });

  it("đang phát thì theo mốc; không phát và có cảnh đang chọn thì theo khoảng của cảnh", () => {
    const sceneRange = { startMs: 2000, endMs: 4000 };
    expect(visibleOverlayIndexes(overlays, { currentMs: 500, playing: true, sceneRange })).toEqual([0]);
    expect(visibleOverlayIndexes(overlays, { currentMs: 500, playing: false, sceneRange })).toEqual([0, 1]);
    expect(visibleOverlayIndexes(overlays, { sceneRange: { startMs: 6000, endMs: 9500 } })).toEqual([]);
  });

  it("stageItems chỉ trả chữ hiện, giữ nguyên mã t<số thứ tự gốc>", () => {
    const state = start();
    expect(stageItems(state).map((item) => item.id)).toEqual(["t0", "t1", "t2"]);
    expect(stageItems(state, { currentMs: 4000 }).map((item) => item.id)).toEqual(["t1"]);
  });
});

describe("cụm chữ tô nổi: chọn bằng từ", () => {
  const text = "Chả cá lăng nướng";
  const withHighlight = (phrase?: string) =>
    createTextState([makeOverlay({ text, style: "body", animation: "highlight", ...(phrase ? { highlight_text: phrase } : {}) })]);

  it("tách từ kèm chỗ đứng trong chữ", () => {
    expect(phraseWords("Chả  cá")).toEqual([
      { word: "Chả", start: 0, end: 3 },
      { word: "cá", start: 5, end: 7 },
    ]);
  });

  it("cụm đã chọn quy về khoảng từ; cụm không còn trong chữ thì không có khoảng", () => {
    expect(phraseSpan(text, "cá lăng")).toEqual([1, 2]);
    expect(phraseSpan(text, "Chả")).toEqual([0, 0]);
    expect(phraseSpan(text, "bún")).toBeNull();
    expect(phraseSpan(text, null)).toBeNull();
  });

  it("bấm từ: chưa chọn thì chọn đúng từ đó; từ liền kề thì nối thêm; trong cụm hoặc xa cụm thì chỉ lấy từ đó", () => {
    expect(phraseAfterClick(text, null, 2)).toBe("lăng");
    expect(phraseAfterClick(text, "lăng", 3)).toBe("lăng nướng");
    expect(phraseAfterClick(text, "lăng", 1)).toBe("cá lăng");
    expect(phraseAfterClick(text, "cá lăng nướng", 2)).toBe("lăng");
    expect(phraseAfterClick(text, "Chả", 3)).toBe("nướng");
    expect(phraseAfterClick(text, "lăng", 9)).toBe("lăng");
  });

  it("setHighlight: nhận cụm có trong chữ, bỏ cụm lạ hoặc kiểu hiện không dùng cụm", () => {
    let state = textReducer(withHighlight("Chả"), { type: "setHighlight", index: 0, phrase: "cá lăng" });
    expect(state.overlays[0].highlight_text).toBe("cá lăng");
    expect(textReducer(state, { type: "setHighlight", index: 0, phrase: "bún" })).toBe(state);
    expect(textReducer(state, { type: "setHighlight", index: 0, phrase: "" })).toBe(state);
    state = textReducer(state, { type: "setAnimation", index: 0, animation: "fade" });
    expect("highlight_text" in state.overlays[0]).toBe(false);
    expect(textReducer(state, { type: "setHighlight", index: 0, phrase: "cá" })).toBe(state);
  });

  it("chọn Tô nổi mà chưa có cụm: lấy từ đầu của chữ để người dùng chỉnh tiếp", () => {
    const state = textReducer(createTextState([makeOverlay({ text, style: "body" })]), { type: "setAnimation", index: 0, animation: "highlight" });
    expect(state.overlays[0].highlight_text).toBe("Chả");
  });
});
