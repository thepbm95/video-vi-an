import { describe, expect, it } from "vitest";
import { TRANSITION_LABELS } from "@/lib/labels";
import { PREVIEW_CSS, previewOf } from "./transitionPreview";

describe("xem trước bằng CSS (xấp xỉ, không phải bản dựng thật)", () => {
  it("mỗi chuyển cảnh trong danh mục có một kiểu xem trước", () => {
    for (const id of Object.keys(TRANSITION_LABELS)) {
      const spec = previewOf(id);
      expect(spec.known, id).toBe(true);
      expect(["a", "b"]).toContain(spec.over);
    }
  });

  it("mã lạ rơi về kiểu mờ chồng và báo known=false", () => {
    expect(previewOf("kieu_la")).toMatchObject({ known: false, anim: "pvo", over: "b" });
  });

  it("mọi hoạt ảnh được nhắc tới đều có @keyframes trong CSS", () => {
    for (const id of Object.keys(TRANSITION_LABELS)) {
      const spec = previewOf(id);
      for (const name of [spec.anim, spec.overlay?.anim].filter((value): value is string => Boolean(value))) {
        expect(PREVIEW_CSS, `${id}: ${name}`).toContain(`@keyframes ${name}`);
      }
    }
  });

  it("tôn trọng người tắt chuyển động", () => {
    expect(PREVIEW_CSS).toContain("prefers-reduced-motion");
  });

  it("không gọi mạng, không @import", () => {
    expect(PREVIEW_CSS).not.toMatch(/@import|url\(|https?:/i);
  });
});
