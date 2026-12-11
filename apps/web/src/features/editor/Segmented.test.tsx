import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import Segmented from "./Segmented";
import { expectNoBannedWords } from "@/test/visibleText";

const OPTIONS = [
  { value: "simple", label: "Đơn giản" },
  { value: "full", label: "Đầy đủ" },
] as const;

describe("Segmented: hai lựa chọn kiểu công tắc", () => {
  it("nhóm có tên và nút đang chọn có aria-pressed=true", () => {
    render(<Segmented ariaLabel="Chế độ hiển thị" options={OPTIONS} value="simple" onChange={() => {}} />);
    expect(screen.getByRole("group", { name: "Chế độ hiển thị" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Đơn giản" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Đầy đủ" })).toHaveAttribute("aria-pressed", "false");
  });

  it("bấm nút khác thì gọi onChange với giá trị mới; bấm nút đang chọn thì không gọi", () => {
    const onChange = vi.fn();
    render(<Segmented ariaLabel="Chế độ hiển thị" options={OPTIONS} value="simple" onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "Đơn giản" }));
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    expect(onChange).toHaveBeenCalledWith("full");
  });

  it("không có chữ kỹ thuật", () => {
    const { container } = render(<Segmented ariaLabel="Chế độ hiển thị" options={OPTIONS} value="full" onChange={() => {}} />);
    expectNoBannedWords(container);
  });
});
