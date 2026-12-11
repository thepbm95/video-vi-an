import { render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import SettingsWorkspaceView from "./SettingsWorkspaceView";
import { expectNoBannedWords } from "@/test/visibleText";
import * as api from "@/lib/api";
import type { SettingsOut, MusicOut } from "@/lib/api";

vi.mock("@/lib/api");

const mockSettings: SettingsOut = {
  editable: ["tiktok_channel_url"],
  effective: {
    data_root: "./data",
  },
  overrides: {},
  secrets_configured: {
    gemini_api_key: false,
  },
};

const mockMusicList: MusicOut[] = [
  {
    id: "mus-1",
    title: "Giai điệu Trống Cơm Acapella Hiện Đại",
    duration_ms: 45000,
    status: "active",
    rights_note: "Bản quyền mua trọn đời từ AudioJungle (License #AJ-9921)",
    media_url: "/api/media/mus-1",
  },
  {
    id: "mus-2",
    title: "Nhạc nền Acoustic guitar mộc mạc",
    duration_ms: 32000,
    status: "pending",
    rights_note: null, // Thiếu ghi chú bản quyền
    media_url: "/api/media/mus-2",
  },
  {
    id: "mus-3",
    title: "Nhạc dân gian hòa tấu sáo trúc",
    duration_ms: 28000,
    status: "pending",
    rights_note: "Giấy phép sử dụng từ tác giả Nguyễn Văn A",
    media_url: "/api/media/mus-3",
  },
];

describe("SettingsWorkspaceView (Bản quyền nhạc)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("không còn khối mạng LAN: không hiện chế độ LAN, địa chỉ máy chủ hay lời nhắc proxy", async () => {
    vi.mocked(api.getSettings).mockResolvedValue(mockSettings);
    vi.mocked(api.getMusicList).mockResolvedValue(mockMusicList);

    const { container } = render(<SettingsWorkspaceView />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Cài đặt" })).toBeInTheDocument();
    });

    expect(screen.queryByRole("region", { name: /mạng cục bộ/i, hidden: true })).not.toBeInTheDocument();
    expect(container.textContent).not.toMatch(/\bLAN\b/);
    expect(container.textContent).not.toMatch(/proxy|tunnel/i);
    expect(screen.queryByText(window.location.host)).not.toBeInTheDocument();
  });

  it("không cho kích hoạt nhạc nếu thiếu ghi chú bản quyền; nhập ghi chú và kích hoạt thành công", async () => {
    vi.mocked(api.getSettings).mockResolvedValue(mockSettings);
    vi.mocked(api.getMusicList).mockResolvedValue(mockMusicList);
    vi.mocked(api.approveMusic).mockResolvedValue({ ...mockMusicList[1], status: "active" });
    vi.mocked(api.retireMusic).mockResolvedValue({ ...mockMusicList[0], status: "retired" });

    render(<SettingsWorkspaceView />);

    await waitFor(() => {
      expect(screen.getByText("Nhạc nền Acoustic guitar mộc mạc")).toBeInTheDocument();
    });

    // Bản nhạc mus-2 chưa có bản quyền -> Ô nhập trống, Nút kích hoạt bị vô hiệu hóa
    const activateBtnMus2 = screen.getByRole("button", { name: /kích hoạt mus-2/i });
    expect(activateBtnMus2).toBeDisabled();
    expect(activateBtnMus2).toHaveAttribute("title", "Không thể kích hoạt nhạc nếu thiếu bằng chứng/ghi chú bản quyền");

    const inputMus2 = screen.getByLabelText(/ghi chú quyền sử dụng mus-2/i);
    // Nhập chỉ khoảng trắng -> vẫn bị disabled, không gọi API
    fireEvent.change(inputMus2, { target: { value: "    " } });
    expect(activateBtnMus2).toBeDisabled();
    fireEvent.click(activateBtnMus2);
    expect(api.approveMusic).not.toHaveBeenCalled();

    // Nhập ghi chú hợp lệ có khoảng trắng thừa -> mở khóa nút và gọi API với chuỗi đã trim
    fireEvent.change(inputMus2, { target: { value: "  Giấy phép thương mại AudioJungle #AJ-999  " } });
    expect(activateBtnMus2).not.toBeDisabled();
    fireEvent.click(activateBtnMus2);

    await waitFor(() => {
      expect(api.approveMusic).toHaveBeenCalledWith("mus-2", {
        rights_note: "Giấy phép thương mại AudioJungle #AJ-999",
      });
    });

    // Bản nhạc mus-3 được điền sẵn từ track.rights_note
    const inputMus3 = screen.getByLabelText(/ghi chú quyền sử dụng mus-3/i);
    expect(inputMus3).toHaveValue("Giấy phép sử dụng từ tác giả Nguyễn Văn A");
    const activateBtnMus3 = screen.getByRole("button", { name: /kích hoạt mus-3/i });
    expect(activateBtnMus3).not.toBeDisabled();

    // Nếu xoá trống ô ghi chú mus-3 -> nút bị vô hiệu hoá ngay
    fireEvent.change(inputMus3, { target: { value: "" } });
    expect(activateBtnMus3).toBeDisabled();

    // Bản nhạc mus-1 đang active -> Có nút ngừng dùng
    const retireBtnMus1 = screen.getByRole("button", { name: /ngừng dùng mus-1/i });
    fireEvent.click(retireBtnMus1);

    await waitFor(() => {
      expect(api.retireMusic).toHaveBeenCalledWith("mus-1");
    });
  });

  it("Menu món, Giọng đọc, Nhạc ở ngoài; Nâng cao gập sẵn chứa cài đặt hệ thống và nhật ký xử lý", async () => {
    vi.mocked(api.getSettings).mockResolvedValue(mockSettings);
    vi.mocked(api.getMusicList).mockResolvedValue(mockMusicList);
    const { container } = render(<SettingsWorkspaceView />);
    const advanced = await screen.findByTestId("settings-advanced");
    expect(advanced.tagName).toBe("DETAILS");
    expect(advanced).not.toHaveAttribute("open");
    expect(within(advanced).getByText("Nâng cao")).toBeInTheDocument();
    expect(within(advanced).getByRole("link", { name: "Mở nhật ký xử lý", hidden: true })).toHaveAttribute("href", "/jobs");
    // Top-level sections of the page root <div> (nested ones such as "Đăng ký giọng mới" are ignored).
    const outside = Array.from(container.querySelectorAll(":scope > div > section[aria-label]")).map((s) =>
      s.getAttribute("aria-label")
    );
    expect(outside).toEqual(["Menu món", "Thông tin nhà hàng", "Giọng đọc", "Nguồn AI viết kịch bản", "Nhạc", "Bài học đã ghi"]);
    expect(container.querySelector("#menu")).not.toBeNull();
    expectNoBannedWords(container);
  });
});
