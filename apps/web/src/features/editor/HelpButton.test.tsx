import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import HelpButton from "./HelpButton";
import { expectNoBannedWords } from "@/test/visibleText";

describe("HelpButton: nút ? giải thích ngắn", () => {
  it("mặc định đóng: aria-expanded=false và chưa có chữ giải thích", () => {
    render(<HelpButton label="Giải thích tạo thêm">Tự mô tả điều bạn muốn.</HelpButton>);
    const button = screen.getByRole("button", { name: "Giải thích tạo thêm" });
    expect(button).toHaveTextContent("?");
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Tự mô tả điều bạn muốn.")).not.toBeInTheDocument();
  });

  it("bấm để mở rồi bấm lại để đóng, aria-expanded đổi theo", () => {
    render(<HelpButton label="Giải thích tạo thêm">Tự mô tả điều bạn muốn.</HelpButton>);
    const button = screen.getByRole("button", { name: "Giải thích tạo thêm" });
    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Tự mô tả điều bạn muốn.")).toBeVisible();
    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Tự mô tả điều bạn muốn.")).not.toBeInTheDocument();
  });

  it("aria-controls trỏ đúng đoạn giải thích khi đang mở", () => {
    render(<HelpButton label="Giải thích">Nội dung.</HelpButton>);
    const button = screen.getByRole("button", { name: "Giải thích" });
    fireEvent.click(button);
    const id = button.getAttribute("aria-controls");
    expect(id).toBeTruthy();
    expect(document.getElementById(id as string)).toHaveTextContent("Nội dung.");
  });

  it("Esc đóng phần giải thích đang mở", () => {
    render(<HelpButton label="Giải thích" defaultOpen>Nội dung.</HelpButton>);
    const button = screen.getByRole("button", { name: "Giải thích" });
    expect(button).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(button, { key: "Escape" });
    expect(button).toHaveAttribute("aria-expanded", "false");
  });

  it("lời giải thích mở nội tuyến như thiết kế v3, không nổi che nội dung", () => {
    render(<HelpButton label="Giải thích" defaultOpen>Nội dung.</HelpButton>);
    const note = screen.getByRole("note");
    expect(note).toHaveClass("text-xs", "text-ed-accent", "bg-ed-accent/[0.08]", "rounded-lg", "px-3", "py-2", "basis-full");
    for (const floating of ["absolute", "fixed", "shadow-lg", "z-20"]) expect(note).not.toHaveClass(floating);
  });

  it("không có chữ kỹ thuật", () => {
    const { container } = render(<HelpButton label="Giải thích tạo thêm" defaultOpen>Hiệu ứng 3D miễn phí; cảnh AI tốn lượt.</HelpButton>);
    expectNoBannedWords(container);
  });
});
