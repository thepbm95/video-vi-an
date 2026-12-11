import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import SourceDetailView from "./SourceDetailView";
import * as api from "@/lib/api";
import type { SourceDetail } from "@/lib/api";
import * as navigation from "next/navigation";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");
vi.mock("next/navigation", () => ({
  usePathname: vi.fn(() => "/sources/src-101"),
}));

const mockDetail: SourceDetail = {
  id: "src-101",
  platform: "tiktok",
  platform_video_id: "tt_101",
  url: "https://tiktok.com/@vian/video/101",
  media_url: "/api/media/src-101",
  caption: "Quy trình hầm nước dùng xương ống 12 tiếng của bếp trưởng",
  duration_ms: 30000,
  source_quality: "1080p",
  import_status: "indexed",
  scene_count: 2,
  created_at: "2026-10-25T10:00:00Z",
  published_at: "2026-10-25T08:00:00Z",
  last_error: null,
  scenes: [
    {
      id: "sc-1",
      start_ms: 0,
      end_ms: 12000,
      keyframe_urls: ["/api/media/kf-sc-1"],
      transcript: "Nước hầm xương được vớt bọt liên tục để đạt độ trong vắt",
      blocked: false,
      crop_safe: true,
    },
    {
      id: "sc-2",
      start_ms: 12000,
      end_ms: 30000,
      keyframe_urls: ["/api/media/kf-sc-2"],
      transcript: "Hương hoa hồi thảo quả lan tỏa ngào ngạt khắp căn bếp",
      blocked: false,
      crop_safe: true,
    },
  ],
};

describe("SourceDetailView & Trình phát có marker cảnh", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("hiển thị trình phát media với đường dẫn /api/media/{id} và các marker cảnh", async () => {
    vi.mocked(api.getSourceDetail).mockResolvedValue(mockDetail);

    render(<SourceDetailView sourceId="src-101" />);

    await waitFor(() => {
      expect(screen.getByText("Quy trình hầm nước dùng xương ống 12 tiếng của bếp trưởng")).toBeInTheDocument();
    });

    // Trình phát video chuẩn bảo mật
    const videoElement = screen.getByTestId("video-player");
    expect(videoElement).toHaveAttribute("src", "/api/media/src-101");

    // Các điểm đánh dấu cảnh (scene markers) trên timeline
    const markers = screen.getAllByTestId("timeline-scene-marker");
    expect(markers).toHaveLength(2);

    // Bấm vào marker cảnh 2 sẽ nhảy thời gian phát
    fireEvent.click(markers[1]);
    expect(screen.getByText(/thời gian: 00:12/i)).toBeInTheDocument();
  });

  it("trình phát và ảnh khung hình giữ tỉ lệ 9:16 của clip dọc, không dùng 16:9", async () => {
    vi.mocked(api.getSourceDetail).mockResolvedValue(mockDetail);

    render(<SourceDetailView sourceId="src-101" />);

    await waitFor(() => {
      expect(screen.getByTestId("video-player")).toBeInTheDocument();
    });

    const playerBox = screen.getByTestId("video-player").parentElement as HTMLElement;
    expect(playerBox).toHaveClass("aspect-[9/16]");
    expect(playerBox).not.toHaveClass("aspect-video");

    const keyframeBox = screen.getByAltText("Keyframe cảnh 1").parentElement as HTMLElement;
    expect(keyframeBox).toHaveClass("aspect-[9/16]");
    expect(keyframeBox).not.toHaveClass("aspect-video");
  });

  it("trang chi tiết clip không có chữ kỹ thuật", async () => {
    vi.mocked(api.getSourceDetail).mockResolvedValue(mockDetail);
    const { container } = render(<SourceDetailView sourceId="src-101" />);
    await screen.findByText("Quy trình hầm nước dùng xương ống 12 tiếng của bếp trưởng");
    expectNoBannedWords(container);
  });

  it("hiển thị danh sách cảnh với phụ đề, keyframe và huy hiệu an toàn crop", async () => {
    vi.mocked(api.getSourceDetail).mockResolvedValue(mockDetail);

    render(<SourceDetailView sourceId="src-101" />);

    await waitFor(() => {
      expect(screen.getByText(/Nước hầm xương được vớt bọt liên tục/i)).toBeInTheDocument();
      expect(screen.getByText(/Hương hoa hồi thảo quả/i)).toBeInTheDocument();
    });

    expect(screen.getAllByText(/an toàn cắt dọc 9:16/i)).toHaveLength(2);
    expect(screen.getByText("00:00 - 00:12")).toBeInTheDocument();
    expect(screen.getByText("00:12 - 00:30")).toBeInTheDocument();
  });

  it("kích hoạt phân tích cảnh lại khi cần (Analyze) và hiển thị thông báo job", async () => {
    vi.mocked(api.getSourceDetail).mockResolvedValue(mockDetail);
    vi.mocked(api.analyzeSource).mockResolvedValue({
      id: "job-analyze-1",
      kind: "source_analyze",
      status: "queued",
      attempt: 1,
      max_attempts: 3,
      created_at: "2026-10-29T10:00:00Z",
      started_at: null,
      finished_at: null,
      last_error: null,
      result: null,
    });

    render(<SourceDetailView sourceId="src-101" />);

    await waitFor(() => {
      expect(screen.getByText("Quy trình hầm nước dùng xương ống 12 tiếng của bếp trưởng")).toBeInTheDocument();
    });

    const analyzeBtn = screen.getByRole("button", { name: /phân tích lại cảnh/i });
    fireEvent.click(analyzeBtn);

    await waitFor(() => {
      expect(api.analyzeSource).toHaveBeenCalledWith("src-101");
    });

    expect(screen.getByText(/đã gửi yêu cầu phân tích lại cảnh/i)).toBeInTheDocument();
  });

  it("trích xuất id nguồn clip từ URL trình duyệt thay vì bị nướng cứng placeholder 'preview'", async () => {
    vi.mocked(navigation.usePathname).mockReturnValue("/sources/src-real-777/");
    vi.mocked(api.getSourceDetail).mockResolvedValue({
      ...mockDetail,
      id: "src-real-777",
    });

    render(<SourceDetailView sourceId="preview" />);

    await waitFor(() => {
      expect(api.getSourceDetail).toHaveBeenCalledWith("src-real-777");
    });
  });

  it("hiển thị thông báo lỗi khi nguồn clip có last_error", async () => {
    vi.mocked(api.getSourceDetail).mockResolvedValue({
      ...mockDetail,
      import_status: "failed",
      last_error: "Thiếu gói phân tích hình ảnh/giọng nói: chạy scripts\\build.ps1 -WithMl rồi bấm Thử lại",
    });

    render(<SourceDetailView sourceId="src-101" />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });

    expect(
      screen.getByText(/thiếu gói phân tích hình ảnh\/giọng nói: chạy scripts\\build\.ps1 -WithMl/i)
    ).toBeInTheDocument();
  });

});
