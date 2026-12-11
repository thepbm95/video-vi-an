import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import FilePick, { NO_FILE_TEXT } from "./FilePick";

describe("FilePick: nút chọn tệp tiếng Việt (U-polish mục 25)", () => {
  it("nhìn thấy nhãn tiếng Việt, không còn 'Choose File | No file chosen'; ô tệp thật vẫn có đó và gọi onChange", () => {
    const onChange = vi.fn();
    const { container } = render(<FilePick id="f" accept=".mp3" buttonLabel="Chọn tệp nhạc" onChange={onChange} fileName={null} />);
    expect(screen.getByText("Chọn tệp nhạc")).toBeInTheDocument();
    expect(screen.getByText(NO_FILE_TEXT)).toBeInTheDocument();
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    expect(input).toHaveClass("sr-only");
    expect(screen.getByLabelText("Chọn tệp nhạc")).toBe(input);
    fireEvent.change(input, { target: { files: [new File(["x"], "a.mp3")] } });
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it("có tên tệp thì hiện tên; không truyền tên thì không hiện dòng tên", () => {
    const { rerender } = render(<FilePick id="f" accept=".mp3" buttonLabel="Chọn" onChange={vi.fn()} fileName="bai-hat.mp3" />);
    expect(screen.getByText("bai-hat.mp3")).toBeInTheDocument();
    rerender(<FilePick id="f" accept=".mp3" buttonLabel="Chọn" onChange={vi.fn()} />);
    expect(screen.queryByText(NO_FILE_TEXT)).toBeNull();
  });
});
