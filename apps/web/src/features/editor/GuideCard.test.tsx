import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EDITOR_STEPS, EDITOR_STEP_HINTS } from "@/lib/labels";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import GuideCard from "./GuideCard";
import { GUIDE_SEEN_KEY } from "./editorText";

const card = () => screen.queryByRole("region", { name: "Hướng dẫn lần đầu" });

describe("H3: thẻ Hướng dẫn bước n/3 lần đầu vào màn biên tập", () => {
  beforeEach(() => window.localStorage.clear());

  it("ba bước đọc từ EDITOR_STEPS (một nguồn với thanh trên) và có gợi ý đã duyệt", () => {
    expect(EDITOR_STEPS).toEqual(["Xem cảnh và sửa chữ", "Đánh dấu và gửi AI sửa", "Dựng thử và chốt duyệt"]);
    expect(EDITOR_STEP_HINTS).toEqual([
      "Bấm từng cảnh để xem hình, hoặc mở Lời & chữ để chỉnh câu chữ trên video.",
      "Chọn Đổi cảnh hoặc Bỏ cảnh ở chỗ chưa ưng rồi bấm Gửi AI sửa tất cả ở góc dưới.",
      "Sang màn Dựng & duyệt để xác nhận tên món, dựng bản xem thử rồi chốt duyệt tải về.",
    ]);
  });

  it("mở đúng bước guideStep: Tiếp đi qua từng bước, bước cuối bấm Xong thì gọi onClose và nhớ đã xem", () => {
    const onClose = vi.fn();
    const { container } = render(<GuideCard guideStep={1} onClose={onClose} />);
    expect(card()).toBeInTheDocument();
    expect(card()).toHaveTextContent("Bước 1/3");
    expect(card()).toHaveTextContent(EDITOR_STEPS[0]);
    expect(card()).toHaveTextContent(EDITOR_STEP_HINTS[0]);
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);

    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục hướng dẫn" }));
    expect(card()).toHaveTextContent("Bước 2/3");
    expect(card()).toHaveTextContent(EDITOR_STEPS[1]);
    expect(window.localStorage.getItem(GUIDE_SEEN_KEY)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục hướng dẫn" }));
    expect(card()).toHaveTextContent("Bước 3/3");
    expect(card()).toHaveTextContent(EDITOR_STEPS[2]);
    expect(screen.queryByRole("button", { name: "Tiếp tục hướng dẫn" })).toBeNull();

    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Xong hướng dẫn" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(window.localStorage.getItem(GUIDE_SEEN_KEY)).toBe("1");
  });

  it("mở theo guideStep thật: có góp ý (bước 2) thì thẻ mở ở Bước 2/3, không ở Bước 1/3", () => {
    render(<GuideCard guideStep={2} onClose={vi.fn()} />);
    expect(card()).toHaveTextContent("Bước 2/3");
    expect(card()).toHaveTextContent(EDITOR_STEPS[1]);
    expect(card()).not.toHaveTextContent("Bước 1/3");
  });

  it("thẻ chưa tắt thì theo guideStep mới khi trạng thái đổi bước, kể cả sau khi người dùng đã bấm Tiếp", () => {
    const onClose = vi.fn();
    const { rerender } = render(<GuideCard guideStep={1} onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục hướng dẫn" }));
    expect(card()).toHaveTextContent("Bước 2/3");
    rerender(<GuideCard guideStep={2} onClose={onClose} />);
    expect(card()).toHaveTextContent("Bước 2/3");
    rerender(<GuideCard guideStep={3} onClose={onClose} />);
    expect(card()).toHaveTextContent("Bước 3/3");
    expect(card()).toHaveTextContent(EDITOR_STEPS[2]);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("guideStep ngoài khoảng 1..3 được kẹp vào khoảng", () => {
    render(<GuideCard guideStep={0} onClose={vi.fn()} />);
    expect(card()).toHaveTextContent("Bước 1/3");
  });

  it("Bỏ qua gọi onClose ngay và nhớ đã xem", () => {
    const onClose = vi.fn();
    render(<GuideCard guideStep={1} onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "Bỏ qua hướng dẫn" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(window.localStorage.getItem(GUIDE_SEEN_KEY)).toBe("1");
  });

  it("không đọc / ghi được bộ nhớ trình duyệt thì vẫn bấm Bỏ qua được", () => {
    const original = Storage.prototype.getItem;
    const originalSet = Storage.prototype.setItem;
    Storage.prototype.getItem = () => {
      throw new Error("chặn");
    };
    Storage.prototype.setItem = () => {
      throw new Error("chặn");
    };
    const onClose = vi.fn();
    try {
      render(<GuideCard guideStep={1} onClose={onClose} />);
      expect(card()).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Bỏ qua hướng dẫn" }));
      expect(onClose).toHaveBeenCalledTimes(1);
    } finally {
      Storage.prototype.getItem = original;
      Storage.prototype.setItem = originalSet;
    }
  });
});
