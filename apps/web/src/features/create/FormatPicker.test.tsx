import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import FormatPicker from "./FormatPicker";
import { expectNoBannedWords } from "@/test/visibleText";

describe("FormatPicker (Kiểu video)", () => {
  it("có Để AI chọn và 7 kiểu, mỗi thẻ một câu mô tả; mặc định Để AI chọn", () => {
    const { container } = render(<FormatPicker value="auto" onChange={vi.fn()} />);
    const group = screen.getByRole("group", { name: "Kiểu video" });
    const radios = within(group).getAllByRole("radio");
    expect(radios).toHaveLength(8);
    expect(within(group).getByLabelText("Để AI chọn")).toBeChecked();
    for (const name of ["Kể chuyện món", "Top 3 món", "Cận cảnh chậm", "Hậu trường bếp", "Góc nhìn khách", "Không gian nhà hàng", "Nhanh dồn dập"]) {
      expect(within(group).getByLabelText(name)).not.toBeChecked();
    }
    expect(within(group).getByLabelText("Top 3 món")).toHaveAccessibleDescription(
      "Giới thiệu 3 món khác nhau, mỗi món một đoạn có tên món."
    );
    expectNoBannedWords(container);
  });

  it("bấm một kiểu thì báo đúng khoá kiểu", () => {
    const onChange = vi.fn();
    render(<FormatPicker value="auto" onChange={onChange} />);
    fireEvent.click(screen.getByLabelText("Nhanh dồn dập"));
    expect(onChange).toHaveBeenCalledWith("fast_montage");
  });
});
