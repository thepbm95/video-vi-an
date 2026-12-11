import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import TemplateArt from "./TemplateArt";

describe("TemplateArt: hình minh hoạ riêng từng mẫu hoạt hoạ (U-polish vòng 3)", () => {
  it("mỗi mẫu có hình SVG riêng, không ảnh ngoài; mẫu lạ dùng khung hình chung", () => {
    const shapes = new Set<string>();
    for (const id of ["dish_title", "logo3d", "dish_carousel", "price_card", "place_card", "intro_card", "la"]) {
      const { container, unmount } = render(<TemplateArt id={id} />);
      expect(container.querySelector("img")).toBeNull();
      const svg = container.querySelector("svg") as SVGElement;
      expect(svg).not.toBeNull();
      shapes.add(svg.innerHTML);
      unmount();
    }
    expect(shapes.size).toBe(7);
  });

  it("mẫu khoá dùng màu chữ mờ, mẫu dùng được dùng màu nhấn; nền riêng #161210 để tách khỏi ô đang chọn", () => {
    render(<TemplateArt id="logo3d" locked />);
    expect(screen.getByTestId("template-art")).toHaveClass("text-ed-faint", "bg-ed-bg");
  });
});
