import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import CostConfirm from "./CostConfirm";
import { expectNoBannedWords } from "@/test/visibleText";

describe("CostConfirm: hỏi lại trước khi tốn lượt", () => {
  it("nói rõ số lượt và có hai nút Đồng ý / Thôi", () => {
    render(<CostConfirm cost={10} onConfirm={() => {}} onCancel={() => {}} />);
    expect(screen.getByRole("group", { name: "Xác nhận tốn lượt" })).toBeInTheDocument();
    expect(screen.getByText(/tốn lượt tạo cảnh AI/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Đồng ý, dùng 10 lượt" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Thôi" })).toBeInTheDocument();
  });

  it("chỉ gọi onConfirm khi bấm Đồng ý, và onCancel khi bấm Thôi", () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(<CostConfirm cost={10} onConfirm={onConfirm} onCancel={onCancel} />);
    fireEvent.click(screen.getByRole("button", { name: "Thôi" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý, dùng 10 lượt" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("mặc định đặt tiêu điểm vào Thôi (nhấn Enter nhầm không tốn lượt) và Esc huỷ", () => {
    const onCancel = vi.fn();
    render(<CostConfirm cost={3} onConfirm={() => {}} onCancel={onCancel} />);
    expect(screen.getByRole("button", { name: "Thôi" })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("group", { name: "Xác nhận tốn lượt" }), { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("có thể đổi câu hỏi theo việc đang làm", () => {
    render(<CostConfirm cost={10} question="Dùng 10 lượt tạo đoạn này?" onConfirm={() => {}} onCancel={() => {}} />);
    expect(screen.getByText("Dùng 10 lượt tạo đoạn này?")).toBeInTheDocument();
  });

  it("có thể đổi chữ nút Đồng ý khi việc chưa trừ lượt ngay", () => {
    const onConfirm = vi.fn();
    render(<CostConfirm cost={10} yesLabel="Đồng ý, sẽ dùng" onConfirm={onConfirm} onCancel={() => {}} />);
    expect(screen.queryByRole("button", { name: "Đồng ý, dùng 10 lượt" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý, sẽ dùng" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("không có chữ kỹ thuật", () => {
    const { container } = render(<CostConfirm cost={10} onConfirm={() => {}} onCancel={() => {}} />);
    expectNoBannedWords(container);
  });
});
