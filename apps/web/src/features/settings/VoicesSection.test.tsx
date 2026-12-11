import { render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import VoicesSection from "./VoicesSection";
import * as api from "@/lib/api";
import type { JobOut, VoiceOut } from "@/lib/api";

vi.mock("@/lib/api");

const manualActive: VoiceOut = {
  id: "voice-1",
  provider: "manual",
  voice: "chu-quan",
  display_name: "Giọng chủ quán",
  language: "vi",
  active: true,
  has_sample: true,
  sample_url: "/api/media/sample/voice-1",
};
const manualNoSample: VoiceOut = {
  id: "voice-2",
  provider: "manual",
  voice: "giong-a",
  display_name: "Giong A",
  language: "vi",
  active: false,
  has_sample: false,
  sample_url: null,
};
const geminiWithSample: VoiceOut = {
  id: "voice-3",
  provider: "gemini",
  voice: "kore",
  display_name: "Gemini Kore",
  language: "vi",
  active: false,
  has_sample: true,
  sample_url: "/api/media/sample/voice-3",
};

const queuedJob = { id: "job-sample-1", kind: "voice_sample", status: "queued" } as unknown as JobOut;

function card(name: string) {
  return screen.getByText(name).closest("[data-voice-card]") as HTMLElement;
}

describe("VoicesSection (giọng đọc: mặc định nhập tay)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.listVoices).mockResolvedValue([manualActive, manualNoSample, geminiWithSample]);
  });

  it("liệt kê giọng, ghi rõ nhập tay là mặc định còn Gemini chỉ là tuỳ chọn", async () => {
    render(<VoicesSection />);
    await screen.findByText("Giọng chủ quán");

    expect(within(card("Giọng chủ quán")).getByText(/nhập tay/i)).toBeInTheDocument();
    expect(within(card("Gemini Kore")).getByText(/tuỳ chọn/i)).toBeInTheDocument();
    expect(within(card("Giọng chủ quán")).getByText(/đang dùng/i)).toBeInTheDocument();
    expect(screen.getByText(/mặc định là giọng nhập tay/i)).toBeInTheDocument();
  });

  it("form đăng ký mặc định chọn nhập tay; thiếu mã giọng hoặc tên -> không gọi API", async () => {
    render(<VoicesSection />);
    await screen.findByText("Giọng chủ quán");

    expect(screen.getByLabelText(/nguồn giọng/i)).toHaveValue("manual");
    fireEvent.click(screen.getByRole("button", { name: /đăng ký giọng/i }));

    expect(await screen.findByText(/nhập mã giọng và tên hiển thị/i)).toBeInTheDocument();
    expect(api.registerVoice).not.toHaveBeenCalled();
  });

  it("đăng ký giọng nhập tay gửi đúng nội dung rồi tải lại danh sách", async () => {
    vi.mocked(api.registerVoice).mockResolvedValue({ ...manualNoSample, id: "voice-9" });
    render(<VoicesSection />);
    await screen.findByText("Giọng chủ quán");

    fireEvent.change(screen.getByLabelText(/mã giọng/i), { target: { value: "  giong-b " } });
    fireEvent.change(screen.getByLabelText(/tên hiển thị/i), { target: { value: " Giong B " } });
    fireEvent.click(screen.getByRole("button", { name: /đăng ký giọng/i }));

    await waitFor(() => {
      expect(api.registerVoice).toHaveBeenCalledWith({
        provider: "manual",
        voice: "giong-b",
        display_name: "Giong B",
        language: "vi",
      });
    });
    await waitFor(() => expect(api.listVoices).toHaveBeenCalledTimes(2));
  });

  it("kích hoạt bị khoá khi chưa có mẫu nghe thử; có mẫu thì gọi activateVoice", async () => {
    vi.mocked(api.activateVoice).mockResolvedValue({ ...geminiWithSample, active: true });
    render(<VoicesSection />);
    await screen.findByText("Giong A");

    const lockedBtn = within(card("Giong A")).getByRole("button", { name: /kích hoạt/i });
    expect(lockedBtn).toBeDisabled();
    fireEvent.click(lockedBtn);
    expect(api.activateVoice).not.toHaveBeenCalled();

    const okBtn = within(card("Gemini Kore")).getByRole("button", { name: /kích hoạt/i });
    expect(okBtn).not.toBeDisabled();
    fireEvent.click(okBtn);
    await waitFor(() => expect(api.activateVoice).toHaveBeenCalledWith("voice-3"));
  });

  it("giọng đang dùng có nút ngừng dùng gọi deactivateVoice", async () => {
    vi.mocked(api.deactivateVoice).mockResolvedValue({ ...manualActive, active: false });
    render(<VoicesSection />);
    await screen.findByText("Giọng chủ quán");

    fireEvent.click(within(card("Giọng chủ quán")).getByRole("button", { name: /ngừng dùng/i }));
    await waitFor(() => expect(api.deactivateVoice).toHaveBeenCalledWith("voice-1"));
  });

  it("lỗi 409 khi kích hoạt hiện thông báo của server", async () => {
    vi.mocked(api.activateVoice).mockRejectedValue(
      Object.assign(new Error("Giọng cần có mẫu đã nghe trước khi kích hoạt"), {
        status: 409,
        code: "voice_not_ready",
      })
    );
    render(<VoicesSection />);
    await screen.findByText("Gemini Kore");
    fireEvent.click(within(card("Gemini Kore")).getByRole("button", { name: /kích hoạt/i }));

    expect(await screen.findByText(/giọng cần có mẫu đã nghe/i)).toBeInTheDocument();
  });

  it("tải mẫu: gửi file cho đúng giọng và hiện liên kết job; định dạng sai thì không gọi API", async () => {
    vi.mocked(api.uploadVoiceSample).mockResolvedValue(queuedJob);
    render(<VoicesSection />);
    await screen.findByText("Giong A");

    const input = within(card("Giong A")).getByLabelText(/tải mẫu/i);
    fireEvent.change(input, { target: { files: [new File([new Uint8Array([1])], "doc.pdf", { type: "application/pdf" })] } });
    expect(await screen.findByText(/định dạng/i)).toBeInTheDocument();
    expect(api.uploadVoiceSample).not.toHaveBeenCalled();

    const wav = new File([new Uint8Array([1, 2])], "mau.wav", { type: "audio/wav" });
    fireEvent.change(input, { target: { files: [wav] } });
    await waitFor(() => expect(api.uploadVoiceSample).toHaveBeenCalledWith("voice-2", wav));
    const link = await screen.findByRole("link", { name: "Xem tiến độ" });
    expect(link).toHaveAttribute("href", "/jobs/job-sample-1");
  });

  it("danh sách rỗng: hướng dẫn đăng ký, không báo lỗi", async () => {
    vi.mocked(api.listVoices).mockResolvedValue([]);
    render(<VoicesSection />);
    expect(await screen.findByText(/chưa có giọng nào/i)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
