import { render, screen, waitFor, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import ProcessingProgress from "./ProcessingProgress";
import * as api from "@/lib/api";

vi.mock("@/lib/api");

const counts = (succeeded: number, queued: number, running = 0, failed = 0) => ({
  succeeded,
  queued,
  running,
  failed,
  total: succeeded + queued + running + failed,
});

function mockByKind(byKind: Record<string, ReturnType<typeof counts>>) {
  vi.mocked(api.getJobCountsByKind).mockResolvedValue(byKind);
}

describe("ProcessingProgress (tiến độ nhập, phân tích, chuẩn bị tìm cảnh)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("hiện số đã xong trên tổng cho từng bước, lấy từ số đếm thật của hàng đợi", async () => {
    mockByKind({
      source_import: counts(94, 0),
      source_analyze: counts(54, 39, 1),
      source_index: counts(0, 54),
    });
    render(<ProcessingProgress />);

    await waitFor(() => {
      expect(screen.getByTestId("done-source_analyze")).toHaveTextContent("54/94 xong");
    });
    expect(screen.getByTestId("done-source_import")).toHaveTextContent("94/94 xong");
    expect(screen.getByTestId("done-source_index")).toHaveTextContent("0/54 xong");
    const bars = screen.getAllByRole("progressbar");
    expect(bars).toHaveLength(3);
    expect(bars[1]).toHaveAttribute("aria-valuenow", "57");
    expect(screen.getByText(/đang chạy 1/)).toBeInTheDocument();
    expect(screen.getByText(/đang chờ 39/)).toBeInTheDocument();
    expect(screen.queryByText(/clip xử lý lỗi/)).not.toBeInTheDocument();
  });

  it("tự cập nhật sau mỗi 5 giây mà không cần bấm nút", async () => {
    vi.useFakeTimers();
    mockByKind({
      source_import: counts(94, 0),
      source_analyze: counts(10, 84),
      source_index: counts(0, 10),
    });
    render(<ProcessingProgress />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(screen.getByTestId("done-source_analyze")).toHaveTextContent("10/94 xong");

    mockByKind({
      source_import: counts(94, 0),
      source_analyze: counts(60, 34),
      source_index: counts(5, 55),
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(screen.getByTestId("done-source_analyze")).toHaveTextContent("60/94 xong");
    expect(screen.getByTestId("done-source_index")).toHaveTextContent("5/60 xong");
  });

  it("báo lỗi và dẫn tới trang tác vụ khi có tác vụ thất bại", async () => {
    mockByKind({
      source_import: counts(94, 0),
      source_analyze: counts(90, 0, 0, 4),
      source_index: counts(0, 0),
    });
    render(<ProcessingProgress />);

    const alert = await screen.findByText(/Có 4 clip xử lý lỗi/);
    expect(alert).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /xem nhật ký xử lý/i })).toHaveAttribute(
      "href",
      "/jobs"
    );
  });

  it("chưa có clip nào thì hướng dẫn nhập clip, không bịa số", async () => {
    mockByKind({
      source_import: counts(0, 0),
      source_analyze: counts(0, 0),
      source_index: counts(0, 0),
    });
    render(<ProcessingProgress />);

    await waitFor(() => {
      expect(screen.getByText(/chưa có clip nào được xử lý/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("API lỗi thì hiện thông báo thay vì số liệu cũ giả", async () => {
    vi.mocked(api.getJobCountsByKind).mockRejectedValue(new Error("Máy chủ không trả lời"));
    render(<ProcessingProgress />);

    expect(await screen.findByText("Máy chủ không trả lời")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });
});
