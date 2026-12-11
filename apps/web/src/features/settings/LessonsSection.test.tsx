import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LessonsSection from "./LessonsSection";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const lesson = (over: Partial<api.FeedbackOut> = {}): api.FeedbackOut => ({
  id: "fb-1",
  created_at: "2026-11-07T03:00:00Z",
  created_by: "Nguoi dung A",
  kind: "wrong_dish",
  reason: "Đây là canh chua",
  timeline_id: "tl-1",
  concept_id: "c-1",
  script_title: "Canh chua cá lóc",
  active: true,
  scenes: [{ scene_id: "s1", wrong_dish: "Cá kho tộ", right_dish: "Canh chua cá lóc", effect: "relabel", keyframe_url: null }],
  ...over,
});
const page = (items: api.FeedbackOut[], total = items.length): api.FeedbackPage => ({ items, total, limit: 50, offset: 0 });

describe("LessonsSection (Cài đặt > Bài học đã ghi)", () => {
  beforeEach(() => vi.clearAllMocks());

  it("liệt kê ngày, người báo, loại, lý do, kịch bản và món liên quan", async () => {
    vi.mocked(api.getFeedback).mockResolvedValue(
      page([lesson(), lesson({ id: "fb-2", kind: "bad_cut", reason: "Cắt vụng", script_title: null, scenes: [{ scene_id: "s2", effect: "demote" }] })])
    );
    const { container } = render(<LessonsSection />);
    expect(await screen.findByText("Đây là canh chua")).toBeInTheDocument();
    expect(screen.getAllByText("07/11 10:00")).toHaveLength(2);
    expect(screen.getAllByText("Nguoi dung A")).toHaveLength(2);
    expect(screen.getByText("Sai món")).toBeInTheDocument();
    expect(screen.getByText("Kịch bản: Canh chua cá lóc")).toBeInTheDocument();
    expect(screen.getByText("không phải Cá kho tộ → là Canh chua cá lóc")).toBeInTheDocument();
    expect(screen.getByText("Kịch bản đã xoá")).toBeInTheDocument();
    expect(screen.getByText("cảnh bị hạ ưu tiên khi tìm")).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("Bỏ bài học này cần xác nhận; Không thì giữ nguyên", async () => {
    vi.mocked(api.getFeedback).mockResolvedValue(page([lesson()]));
    vi.mocked(api.retireFeedback).mockResolvedValue(lesson({ active: false }));
    render(<LessonsSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Bỏ bài học này" }));
    expect(screen.getByText("Bỏ bài học này? Hệ thống sẽ quên nó: nhãn cảnh trở lại như trước.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Không" }));
    expect(api.retireFeedback).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Bỏ bài học này" }));
    fireEvent.click(screen.getByRole("button", { name: "Bỏ bài học" }));
    await waitFor(() => expect(api.retireFeedback).toHaveBeenCalledWith("fb-1"));
    await waitFor(() => expect(screen.queryByText("Đây là canh chua")).toBeNull());
  });

  it("chưa có bài học thì nói vậy; Xem thêm tải trang sau", async () => {
    vi.mocked(api.getFeedback).mockResolvedValueOnce(page([], 0));
    const { unmount } = render(<LessonsSection />);
    expect(await screen.findByText("Chưa có bài học nào.")).toBeInTheDocument();
    unmount();
    vi.mocked(api.getFeedback).mockResolvedValueOnce(page([lesson()], 2)).mockResolvedValueOnce({ items: [lesson({ id: "fb-2", reason: "Thứ hai" })], total: 2, limit: 50, offset: 1 });
    render(<LessonsSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Xem thêm" }));
    expect(await screen.findByText("Thứ hai")).toBeInTheDocument();
    expect(api.getFeedback).toHaveBeenLastCalledWith({ limit: 50, offset: 1 });
    expect(screen.queryByRole("button", { name: "Xem thêm" })).toBeNull();
  });

  it("không tải được thì báo lỗi dễ hiểu", async () => {
    vi.mocked(api.getFeedback).mockRejectedValue(new Error("network"));
    render(<LessonsSection />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa tải được danh sách bài học.");
  });

  it("lỗi tải có nút Thử lại; bấm thì tải lại và hiện danh sách", async () => {
    vi.mocked(api.getFeedback).mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce(page([lesson()]));
    const { container } = render(<LessonsSection />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa tải được danh sách bài học.");
    expect(screen.queryByText("Chưa có bài học nào.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    expect(await screen.findByText("Đây là canh chua")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(api.getFeedback).toHaveBeenLastCalledWith({ limit: 50 });
    expectNoBannedWords(container);
  });

  it("Xem thêm lỗi thì giữ danh sách cũ và cho Thử lại đúng trang đó", async () => {
    vi.mocked(api.getFeedback)
      .mockResolvedValueOnce(page([lesson()], 2))
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValueOnce({ items: [lesson({ id: "fb-2", reason: "Thứ hai" })], total: 2, limit: 50, offset: 1 });
    render(<LessonsSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Xem thêm" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa tải được danh sách bài học.");
    expect(screen.getByText("Đây là canh chua")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    expect(await screen.findByText("Thứ hai")).toBeInTheDocument();
    expect(api.getFeedback).toHaveBeenLastCalledWith({ limit: 50, offset: 1 });
  });

  it("bỏ bài học lỗi thì báo, giữ bài học và không hiện Thử lại tải danh sách", async () => {
    vi.mocked(api.getFeedback).mockResolvedValue(page([lesson()]));
    vi.mocked(api.retireFeedback).mockRejectedValue(new Error("boom"));
    render(<LessonsSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Bỏ bài học này" }));
    fireEvent.click(screen.getByRole("button", { name: "Bỏ bài học" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa bỏ được bài học. Thử lại.");
    expect(screen.getByText("Đây là canh chua")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Thử lại" })).toBeNull();
  });
});
