import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import Navigation from "./Navigation";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));
vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ session: { authenticated: true, display_name: "Bếp Trưởng Vị An" }, logout: vi.fn() }),
}));

describe("Navigation", () => {
  it("menu 4 mục, không có chữ kỹ thuật", () => {
    const { container } = render(<Navigation />);
    const nav = screen.getByRole("navigation", { name: "Menu chính" });
    expect(within(nav).getAllByRole("link").map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["Tạo video", "/"],
      ["Video của tôi", "/videos"],
      ["Kho clip", "/sources"],
      ["Cài đặt", "/settings"],
    ]);
    expect(within(nav).getByRole("link", { name: "Tạo video" })).toHaveAttribute("aria-current", "page");
    expectNoBannedWords(container);
  });
});
