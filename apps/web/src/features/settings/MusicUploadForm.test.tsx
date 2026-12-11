import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import MusicUploadForm from "./MusicUploadForm";
import * as api from "@/lib/api";
import type { JobOut } from "@/lib/api";

vi.mock("@/lib/api");

const queuedJob = { id: "job-music-1", kind: "music_import", status: "queued" } as unknown as JobOut;

function pickFile(name = "nhac.mp3", type = "audio/mpeg") {
  const file = new File([new Uint8Array([1, 2, 3])], name, { type });
  fireEvent.change(screen.getByLabelText(/tệp nhạc/i), { target: { files: [file] } });
  return file;
}

describe("MusicUploadForm (tải nhạc tuỳ chọn + ghi chú quyền)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("nêu rõ nhạc là tuỳ chọn và gợi ý cách ghi nguồn, không phải cảnh báo thiếu nhạc", () => {
    render(<MusicUploadForm />);
    expect(screen.getByText(/tuỳ chọn/i)).toBeInTheDocument();
    expect(
      screen.getByPlaceholderText(/youtube audio library, không cần ghi nguồn, tải/i)
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("ghi chú quyền trống hoặc chỉ khoảng trắng -> không gọi API nào", async () => {
    render(<MusicUploadForm />);
    pickFile();
    fireEvent.change(screen.getByLabelText(/ghi chú quyền sử dụng/i), { target: { value: "   " } });

    const submit = screen.getByRole("button", { name: /tải nhạc lên/i });
    fireEvent.click(submit);

    expect(await screen.findByText(/cần ghi rõ nguồn gốc/i)).toBeInTheDocument();
    expect(api.uploadMusicFile).not.toHaveBeenCalled();
    expect(api.importMusic).not.toHaveBeenCalled();
  });

  it("chưa chọn file -> không gọi API", async () => {
    render(<MusicUploadForm />);
    fireEvent.change(screen.getByLabelText(/ghi chú quyền sử dụng/i), {
      target: { value: "YouTube Audio Library, không cần ghi nguồn" },
    });
    fireEvent.click(screen.getByRole("button", { name: /tải nhạc lên/i }));

    expect(await screen.findByText(/chọn một tệp nhạc/i)).toBeInTheDocument();
    expect(api.uploadMusicFile).not.toHaveBeenCalled();
  });

  it("định dạng không được phép -> từ chối trước khi gọi API", async () => {
    render(<MusicUploadForm />);
    pickFile("video.mp4", "video/mp4");
    fireEvent.change(screen.getByLabelText(/ghi chú quyền sử dụng/i), {
      target: { value: "YouTube Audio Library" },
    });
    fireEvent.click(screen.getByRole("button", { name: /tải nhạc lên/i }));

    expect(await screen.findByText(/định dạng/i)).toBeInTheDocument();
    expect(api.uploadMusicFile).not.toHaveBeenCalled();
  });

  it("thành công -> tải file rồi gửi tiêu đề + ghi chú đã trim, hiện liên kết job", async () => {
    vi.mocked(api.uploadMusicFile).mockResolvedValue({ upload_id: "abc123", size: 3 });
    vi.mocked(api.importMusic).mockResolvedValue(queuedJob);
    const onQueued = vi.fn();
    render(<MusicUploadForm onQueued={onQueued} />);

    const file = pickFile();
    fireEvent.change(screen.getByLabelText(/tiêu đề/i), { target: { value: "  Nhạc quán chiều  " } });
    fireEvent.change(screen.getByLabelText(/ghi chú quyền sử dụng/i), {
      target: { value: "  YouTube Audio Library, không cần ghi nguồn, tải 30/10  " },
    });
    fireEvent.click(screen.getByRole("button", { name: /tải nhạc lên/i }));

    await waitFor(() => {
      expect(api.importMusic).toHaveBeenCalledWith({
        upload_id: "abc123",
        title: "Nhạc quán chiều",
        rights_note: "YouTube Audio Library, không cần ghi nguồn, tải 30/10",
      });
    });
    expect(api.uploadMusicFile).toHaveBeenCalledWith(file);
    const link = await screen.findByRole("link", { name: "Xem tiến độ" });
    expect(link).toHaveAttribute("href", "/jobs/job-music-1");
    expect(onQueued).toHaveBeenCalledWith(queuedJob);
  });

  it("lỗi từ server hiện nguyên văn và không hiện liên kết job", async () => {
    vi.mocked(api.uploadMusicFile).mockRejectedValue(new Error("Tệp không phải âm thanh hợp lệ"));
    render(<MusicUploadForm />);
    pickFile();
    fireEvent.change(screen.getByLabelText(/ghi chú quyền sử dụng/i), {
      target: { value: "Nhạc tự sáng tác" },
    });
    fireEvent.click(screen.getByRole("button", { name: /tải nhạc lên/i }));

    expect(await screen.findByText("Tệp không phải âm thanh hợp lệ")).toBeInTheDocument();
    expect(api.importMusic).not.toHaveBeenCalled();
    expect(screen.queryByRole("link", { name: "Xem tiến độ" })).not.toBeInTheDocument();
  });
});
