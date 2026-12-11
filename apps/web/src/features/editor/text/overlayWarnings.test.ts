import { describe, expect, it } from "vitest";
import type { EditorTextOverlay } from "../editorFixtures.types";
import { describeOverlayWarning, sceneNumberOfMs } from "./overlayWarnings";

const overlay = (text: string, startMs: number): EditorTextOverlay => ({ text, start_ms: startMs, end_ms: startMs + 2000, style: "body" }) as EditorTextOverlay;
const clips = [
  { timeline_in_ms: 0, duration_ms: 3000 },
  { timeline_in_ms: 3000, duration_ms: 3000 },
  { timeline_in_ms: 6000, duration_ms: 3000 },
];

describe("lời máy chủ gọi chữ là 'Chữ số N' (U-polish mục 6)", () => {
  const overlays = [overlay("Món ngon chờ bạn", 0), overlay("Nóng hổi từng thìa", 3200), overlay("Giòn rụm!", 6500)];

  it("đổi thành “trích nội dung” · cảnh X theo giờ bắt đầu của dòng chữ", () => {
    expect(describeOverlayWarning("Chữ số 2: chữ đang xoay 10 độ nên kiểu hiện “Tô nổi” không dựng được.", overlays, clips)).toBe(
      "“Nóng hổi từng thìa” · cảnh 2: chữ đang xoay 10 độ nên kiểu hiện “Tô nổi” không dựng được."
    );
    expect(describeOverlayWarning("Chữ số 3: gần mép.", overlays, clips)).toBe("“Giòn rụm!” · cảnh 3: gần mép.");
  });

  it("máy chủ đã kèm trích ngắn trong ngoặc thì dùng trích đầy đủ của mình, không lặp", () => {
    expect(describeOverlayWarning("Chữ số 1 (“Món ngon”): đè mặt người.", overlays, clips)).toBe("“Món ngon chờ bạn” · cảnh 1: đè mặt người.");
  });

  it("số không có dòng chữ nào (hoặc chữ trống) thì giữ nguyên, không đoán", () => {
    expect(describeOverlayWarning("Chữ số 9 không có: video đang có 3 chữ.", overlays, clips)).toBe("Chữ số 9 không có: video đang có 3 chữ.");
    expect(describeOverlayWarning("Chữ số 1: lỗi.", [overlay("  ", 0)], clips)).toBe("Chữ số 1: lỗi.");
  });

  it("chữ dài thì cắt gọn; không tìm được cảnh thì chỉ có trích", () => {
    const long = [overlay("Một dòng chữ rất dài, dài hơn hẳn hai mươi tám ký tự cho phép", 99000)];
    expect(describeOverlayWarning("Chữ số 1: x", long, clips)).toBe("“Một dòng chữ rất dài, dài h…”: x");
  });

  it("sceneNumberOfMs: cảnh chứa mốc giờ, hoặc null", () => {
    expect(sceneNumberOfMs(clips, 0)).toBe(1);
    expect(sceneNumberOfMs(clips, 2999)).toBe(1);
    expect(sceneNumberOfMs(clips, 3000)).toBe(2);
    expect(sceneNumberOfMs(clips, 9000)).toBeNull();
  });
});
