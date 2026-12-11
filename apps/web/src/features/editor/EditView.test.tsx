import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import EditView from "./EditView";
import { editorTimeline, makeEditorTimeline } from "./editorFixtures";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, getTimelineDetail: vi.fn() };
});

const open = (query: string) => window.history.replaceState(null, "", `/edit/${query}`);

describe("EditView: khung màn biên tập", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getTimelineDetail).mockResolvedValue(editorTimeline);
  });
  afterEach(() => window.history.replaceState(null, "", "/"));

  it("không có ?timeline= thì báo chưa chọn video và có đường về Tạo video", () => {
    open("");
    const { container } = render(<EditView />);
    expect(screen.getByText(/Chưa chọn video để biên tập/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Về Tạo video/ })).toHaveAttribute("href", "/");
    expect(api.getTimelineDetail).not.toHaveBeenCalled();
    expectNoBannedWords(container);
  });

  it("đọc id từ ?timeline= và hiện tên video cùng trạng thái ở thanh trên", async () => {
    open(`?timeline=${editorTimeline.id}`);
    vi.mocked(api.getTimelineDetail).mockResolvedValue(makeEditorTimeline({ render_status: "awaiting_human_review" }));
    render(<EditView />);
    await waitFor(() => expect(api.getTimelineDetail).toHaveBeenCalledWith(editorTimeline.id));
    const banner = await screen.findByRole("banner");
    expect(within(banner).getByRole("heading", { level: 1 })).toHaveTextContent(editorTimeline.title ?? "");
    expect(within(banner).getByText("Chờ duyệt")).toBeInTheDocument();
    expect(within(banner).getByRole("link", { name: "Về Video của tôi" })).toHaveAttribute("href", "/videos");
  });

  it("video chưa dựng hiện 'Chưa dựng'", async () => {
    open("?timeline=abc");
    render(<EditView />);
    expect(await screen.findByText("Chưa dựng")).toBeInTheDocument();
  });

  it("bản đã duyệt hiện 'Đã duyệt'", async () => {
    open("?timeline=abc");
    vi.mocked(api.getTimelineDetail).mockResolvedValue(makeEditorTimeline({ render_status: "approved" }));
    render(<EditView />);
    expect(await screen.findByText("Đã duyệt")).toBeInTheDocument();
  });

  it("tải lỗi thì hiện lời dễ hiểu, không lộ lỗi thô", async () => {
    open("?timeline=abc");
    vi.mocked(api.getTimelineDetail).mockRejectedValue(new Error("timeline json SHA-256 failed"));
    const { container } = render(<EditView />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Chưa mở được video này/);
    expectNoBannedWords(container);
  });

  it("chế độ Đơn giản (mặc định) có 2 cột, Đầy đủ thêm cột trái", async () => {
    open("?timeline=abc");
    render(<EditView />);
    await screen.findByRole("heading", { level: 1 });
    expect(screen.getByRole("button", { name: "Đơn giản" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("complementary", { name: "Cột trái" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    expect(screen.getByRole("complementary", { name: "Cột trái" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Đầy đủ" })).toHaveAttribute("aria-pressed", "true");
  });

  it("nút Hướng dẫn mở/ẩn 3 bước và đổi nhãn theo trạng thái", async () => {
    window.localStorage.setItem("vian.editor.guide.seen", "1"); // đã xem thẻ lần đầu: thẻ đóng, nút hiện "Hướng dẫn · bước n/3"
    open("?timeline=abc");
    render(<EditView />);
    await screen.findByRole("heading", { level: 1 });
    const toggle = screen.getByRole("button", { name: "Hiện hướng dẫn" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveTextContent("Hướng dẫn · bước 1/3");
    expect(screen.queryByRole("list", { name: "Các bước" })).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Ẩn hướng dẫn" })).toHaveAttribute("aria-expanded", "true");
    expect(within(screen.getByRole("list", { name: "Các bước" })).getAllByRole("listitem")).toHaveLength(3);
  });

  it("khung full-màn không cuộn và không có chân trang", async () => {
    open("?timeline=abc");
    const { container } = render(<EditView />);
    await screen.findByRole("heading", { level: 1 });
    expect(container.firstElementChild).toHaveClass("h-screen", "overflow-hidden");
    expect(screen.queryByRole("contentinfo")).not.toBeInTheDocument();
  });

  it("không có chữ kỹ thuật ở cả hai chế độ", async () => {
    open("?timeline=abc");
    const { container } = render(<EditView />);
    await screen.findByRole("heading", { level: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Hiện hướng dẫn" }));
    expectNoBannedWords(container);
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    expectNoBannedWords(container);
  });
});
