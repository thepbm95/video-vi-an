import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import SceneSearchView from "./SceneSearchView";
import * as api from "@/lib/api";
import type { SceneHitOut } from "@/lib/api";

vi.mock("@/lib/api");

const sampleQueries = [
  "cảnh rót nước mắm chấm nem giòn rụm",
  "đầu bếp xào bò lửa lớn chảo gang",
  "cận cảnh khói bốc nghi ngút từ bát phở bò tái lăn",
  "khách hàng mỉm cười gật đầu khi thưởng thức món ăn",
  "không gian quán ấm cúng ánh đèn vàng buổi tối",
];

const mockSearchHits: SceneHitOut[] = [
  {
    scene_id: "sc-hit-1",
    source_id: "src-101",
    start_ms: 5000,
    end_ms: 9500,
    score: 0.94,
    similarity: 0.92,
    lexical: 0.88,
    quality: 0.95,
    recent_uses: 1,
    keyframe_urls: ["/api/media/kf-hit-1"],
    verified_dishes: [],
    transcript: "Nước mắm chua ngọt sóng sánh rót đều lên từng miếng nem rán vàng ruộm",
  },
  {
    scene_id: "sc-hit-2",
    source_id: "src-102",
    start_ms: 12000,
    end_ms: 18000,
    score: 0.86,
    similarity: 0.85,
    lexical: 0.80,
    quality: 0.90,
    recent_uses: 0,
    keyframe_urls: ["/api/media/kf-hit-2"],
    verified_dishes: [],
    transcript: "Chấm nem giòn tan, vị đậm đà lan tỏa",
  },
];

describe("SceneSearchView (Tìm kiếm cảnh ngữ nghĩa)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it.each(sampleQueries)(
    "hỗ trợ tìm kiếm với 5 câu tiếng Việt mẫu: '%s'",
    async (query) => {
      vi.mocked(api.searchScenes).mockResolvedValue(mockSearchHits);

      render(<SceneSearchView />);

      const searchInput = screen.getByPlaceholderText(/nhập từ khóa hoặc mô tả cảnh quay bằng tiếng việt/i);
      fireEvent.change(searchInput, { target: { value: query } });

      const searchBtn = screen.getByRole("button", { name: /tìm cảnh/i });
      fireEvent.click(searchBtn);

      await waitFor(() => {
        expect(api.searchScenes).toHaveBeenCalledWith({ q: query, limit: 20 });
      });

      expect(screen.getByText(/tìm thấy 2 cảnh phù hợp/i)).toBeInTheDocument();
      expect(screen.getByText(/độ khớp: 94%/i)).toBeInTheDocument();
      expect(screen.getByText("Nước mắm chua ngọt sóng sánh rót đều lên từng miếng nem rán vàng ruộm")).toBeInTheDocument();
    }
  );

  it("ảnh khung hình kết quả tìm cảnh giữ tỉ lệ 9:16", async () => {
    vi.mocked(api.searchScenes).mockResolvedValue(mockSearchHits);

    render(<SceneSearchView />);

    const searchInput = screen.getByPlaceholderText(/nhập từ khóa hoặc mô tả cảnh quay bằng tiếng việt/i);
    fireEvent.change(searchInput, { target: { value: sampleQueries[0] } });
    fireEvent.click(screen.getByRole("button", { name: /tìm cảnh/i }));

    await waitFor(() => {
      expect(screen.getByText(/tìm thấy 2 cảnh phù hợp/i)).toBeInTheDocument();
    });

    const keyframeBox = screen.getAllByAltText("Khung hình cảnh quay")[0].parentElement as HTMLElement;
    expect(keyframeBox).toHaveClass("aspect-[9/16]");
    expect(keyframeBox).not.toHaveClass("aspect-video");
  });

  it("hiển thị gợi ý 5 câu tìm kiếm mẫu để nhân viên bấm nhanh", async () => {
    vi.mocked(api.searchScenes).mockResolvedValue(mockSearchHits);

    render(<SceneSearchView />);

    // Kiểm tra các chip gợi ý nhanh hiển thị trên giao diện
    for (const q of sampleQueries) {
      expect(screen.getByText(q)).toBeInTheDocument();
    }

    // Bấm vào chip gợi ý thứ nhất
    fireEvent.click(screen.getByText(sampleQueries[0]));

    await waitFor(() => {
      expect(api.searchScenes).toHaveBeenCalledWith({ q: sampleQueries[0], limit: 20 });
    });
  });

  it("hiển thị trạng thái rỗng khi không tìm thấy cảnh khớp", async () => {
    vi.mocked(api.searchScenes).mockResolvedValue([]);

    render(<SceneSearchView />);

    const searchInput = screen.getByPlaceholderText(/nhập từ khóa hoặc mô tả cảnh quay bằng tiếng việt/i);
    fireEvent.change(searchInput, { target: { value: "món bánh mì nướng cay cấp 7" } });
    fireEvent.click(screen.getByRole("button", { name: /tìm cảnh/i }));

    await waitFor(() => {
      expect(screen.getByText(/không tìm thấy cảnh quay nào khớp với mô tả/i)).toBeInTheDocument();
    });
  });

  it("hiển thị lỗi khi backend tìm kiếm gặp trục trặc", async () => {
    vi.mocked(api.searchScenes).mockRejectedValue(new Error("Lỗi mô hình vector embedding cục bộ"));

    render(<SceneSearchView />);

    const searchInput = screen.getByPlaceholderText(/nhập từ khóa hoặc mô tả cảnh quay bằng tiếng việt/i);
    fireEvent.change(searchInput, { target: { value: "phở bò" } });
    fireEvent.click(screen.getByRole("button", { name: /tìm cảnh/i }));

    await waitFor(() => {
      expect(screen.getByText("Chưa tìm được cảnh lúc này. Thử lại sau.")).toBeInTheDocument();
      expect(screen.queryByText(/vector/i)).toBeNull();
    });
  });

  it("hỗ trợ áp dụng bộ lọc (món ăn, tag loại cảnh, thời lượng, số lần dùng gần đây)", async () => {
    vi.mocked(api.searchScenes).mockResolvedValue(mockSearchHits);

    render(<SceneSearchView />);

    // Mở bộ lọc
    fireEvent.click(screen.getByRole("button", { name: /bộ lọc/i }));

    // Nhập từ khóa tìm kiếm
    const searchInput = screen.getByPlaceholderText(/nhập từ khóa hoặc mô tả cảnh quay bằng tiếng việt/i);
    fireEvent.change(searchInput, { target: { value: "thịt kho tàu" } });

    // Điền các trường lọc
    fireEvent.change(screen.getByPlaceholderText("VD: thịt kho, nem"), { target: { value: "thịt kho" } });
    fireEvent.change(screen.getByPlaceholderText("VD: cận cảnh món"), { target: { value: "cận cảnh" } });
    fireEvent.change(screen.getByPlaceholderText("Min (s)"), { target: { value: "2" } });
    fireEvent.change(screen.getByPlaceholderText("Max (s)"), { target: { value: "5" } });
    fireEvent.change(screen.getByPlaceholderText("VD: 0 (chưa dùng)"), { target: { value: "1" } });

    // Bấm Tìm cảnh
    fireEvent.click(screen.getByRole("button", { name: /tìm cảnh/i }));

    await waitFor(() => {
      expect(api.searchScenes).toHaveBeenCalledWith({
        q: "thịt kho tàu",
        limit: 20,
        dish: "thịt kho",
        tag: "cận cảnh",
        min_duration_ms: 2000,
        max_duration_ms: 5000,
        max_recent_uses: 1,
      });
    });
  });
});
