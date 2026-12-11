import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import BuildReview from "./BuildReview";

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getTimelineDetail: vi.fn(),
    getJobDetail: vi.fn(),
    getJobs: vi.fn(),
    getClaims: vi.fn(),
    getVoices: vi.fn(),
    getMenuItems: vi.fn(),
    getReviewDetail: vi.fn(),
    renderScript: vi.fn(),
    approveClaim: vi.fn(),
    editClaim: vi.fn(),
    approveReview: vi.fn(),
    reviseReview: vi.fn(),
    rejectReview: vi.fn(),
    getSuggestions3d: vi.fn(),
    askSuggestions3d: vi.fn(),
  };
});
const mocked = vi.mocked(api);

type Audio = { voiceover?: boolean; keepSource?: boolean; profile?: string | null };
const timeline = (status: api.RenderStatus | null, audio: Audio = {}, over: Partial<api.TimelineDetail> = {}): api.TimelineDetail =>
  ({
    id: "tl-1",
    concept_id: "c-1",
    script_id: "sc-1",
    title: "Chả cá",
    hook: "Móc câu",
    caption: "Lời đăng",
    hashtags: [],
    duration_ms: 26000,
    validation_status: "valid",
    needs_claim_review: false,
    featured: false,
    created_at: "2026-12-10T03:00:00Z",
    render_id: status ? "r-1" : null,
    render_status: status,
    data: { tracks: { audio: { keep_source_audio: audio.keepSource ?? false, voiceover: { enabled: audio.voiceover ?? false, script: audio.voiceover ? "Lời đọc" : null, voice_profile_id: audio.profile ?? null } } } },
    lineage: { clips: [{ index: 0, scene_id: "s0", timeline_in_ms: 0, duration_ms: 26000, source_in_ms: 0, source_out_ms: 26000, layout: "single", panels: [] }], timeline_id: "tl-1" },
    validation_report: {},
    ...over,
  }) as unknown as api.TimelineDetail;

const reviewOf = (status: api.RenderStatus, over: Partial<api.ReviewDetail> = {}): api.ReviewDetail =>
  ({
    id: "r-1",
    timeline_id: "tl-1",
    title: "Chả cá",
    status,
    hook: "Móc câu",
    caption: "Lời đăng bài chả cá",
    hashtags: ["#ViAn"],
    preview_url: "/api/media/r-1-preview",
    review_url: "/api/media/r-1-review",
    download_url: null,
    caption_url: null,
    cover_url: null,
    updated_at: "2026-12-10T03:30:00Z",
    warnings: [],
    technical: {},
    editorial: null,
    lineage: { clips: [], timeline_id: "tl-1" },
    history: [],
    last_error: null,
    ...over,
  }) as unknown as api.ReviewDetail;

const claim = (over: Partial<api.ClaimView>): api.ClaimView =>
  ({ index: 0, text: "Chả cá lăng cuốn tay", kind: "dish_name", dish_name: "Chả cá lăng", evidence: [], human_review: false, approved: false, blocking: false, ...over }) as api.ClaimView;

const voice = (id: string, name: string): api.VoiceOut => ({ id, display_name: name, active: true, has_sample: true, sample_url: `/api/media/sample-${id}`, language: "vi", provider: "gemini", voice: name }) as api.VoiceOut;

const open = async (
  detail: api.TimelineDetail,
  options: { claims?: api.ClaimView[]; voices?: api.VoiceOut[]; review?: api.ReviewDetail | null } = {}
) => {
  mocked.getTimelineDetail.mockResolvedValue(detail);
  mocked.getClaims.mockResolvedValue(options.claims ?? []);
  mocked.getVoices.mockResolvedValue(options.voices ?? []);
  mocked.getMenuItems.mockResolvedValue([{ id: "m1" }] as never);
  mocked.getJobs.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 } as never);
  if (detail.render_status) mocked.getReviewDetail.mockResolvedValue(options.review ?? reviewOf(detail.render_status));
  const onOpenView = vi.fn();
  const view = render(<BuildReview detail={detail} onOpenView={onOpenView} />);
  return { ...view, onOpenView };
};

beforeEach(() => {
  vi.resetAllMocks();
});

describe("BuildReview: trạng thái dựng thật (a)", () => {
  it("chưa dựng: hiện nút Dựng video, không có công tắc Đang dựng / Xong / Lỗi của bản vẽ mẫu", async () => {
    await open(timeline(null));
    expect(await screen.findByRole("button", { name: "Dựng video" })).toBeEnabled();
    expect(screen.getByTestId("video-status")).toHaveTextContent("Chưa dựng");
    expect(screen.queryByRole("group", { name: /Xem thử 3 trạng thái/ })).not.toBeInTheDocument();
    for (const name of ["Đang dựng", "Xong", "Lỗi"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  });

  it("bấm Dựng video gọi đúng API dựng của kịch bản và chuyển sang đang dựng", async () => {
    const { rerender } = await open(timeline(null));
    mocked.renderScript.mockResolvedValue({ id: "job-1" } as never);
    mocked.getJobDetail.mockResolvedValue({ id: "job-1", status: "running" } as never);
    mocked.getTimelineDetail.mockResolvedValue(timeline("rendering_review"));
    fireEvent.click(await screen.findByRole("button", { name: "Dựng video" }));
    await waitFor(() => expect(mocked.renderScript).toHaveBeenCalledWith("sc-1"));
    expect(await screen.findByText(/Đang dựng video/)).toBeInTheDocument();
    expect(screen.getByTestId("video-status")).toHaveTextContent("Đang dựng");
    rerender(<BuildReview detail={timeline(null)} onOpenView={vi.fn()} />);
  });

  it("đang dựng sẵn từ trước: hiện tiến độ thật theo chặng, không hiện nút quyết định", async () => {
    mocked.getJobDetail.mockResolvedValue(null as never);
    await open(timeline("technical_qc"));
    expect(await screen.findByText(/AI đang kiểm tra hình và tiếng/)).toBeInTheDocument();
    expect(screen.getByText(/Chặng 3\/4/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Chốt duyệt video này" })).not.toBeInTheDocument();
    expect(screen.getByText("Chờ dựng xong bản xem thử rồi mới quyết định được.")).toBeInTheDocument();
  });

  it("dựng lỗi: nói lỗi thật bằng tiếng Việt và cho thử dựng lại", async () => {
    await open(timeline("failed"), { review: reviewOf("failed", { last_error: "Thiếu hình cảnh 9" }) });
    expect(await screen.findByText("Chưa dựng được bản xem thử")).toBeInTheDocument();
    expect(screen.getByText("Thiếu hình cảnh 9")).toBeInTheDocument();
    expect(screen.getByTestId("video-status")).toHaveTextContent("Lỗi khi dựng");
    expect(screen.getByRole("button", { name: "Thử dựng lại" })).toBeEnabled();
  });
});

describe("BuildReview: thanh đáy và thời lượng theo trạng thái thật (U-state)", () => {
  it("bản dựng mới nhất lỗi và chưa có bản xem được: thanh đáy không ghi 'Bản dựng thử', khoá Tải bản xem thử", async () => {
    await open(timeline("failed"), { review: reviewOf("failed", { last_error: "Thiếu hình cảnh 9" }) });
    expect(await screen.findByText("Chưa dựng được bản xem thử")).toBeInTheDocument();
    expect(screen.queryByText(/Bản dựng thử/)).not.toBeInTheDocument();
    expect(screen.getByText("Chưa có bản dựng")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Tải bản xem thử" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Tải bản xem thử" })).toBeDisabled();
  });

  it("dựng lại lỗi nhưng bản trước còn xem được: thanh đáy nói rõ 'Bản trước' và vẫn tải được bản đó", async () => {
    await open(timeline("rejected"));
    mocked.renderScript.mockResolvedValue({ id: "job-9" } as never);
    mocked.getJobDetail.mockResolvedValue({ id: "job-9", status: "failed", last_error: "Hết chỗ trống" } as never);
    fireEvent.click(await screen.findByRole("button", { name: "Dựng lại bản mới" }));
    expect(await screen.findByText("Chưa dựng được bản xem thử")).toBeInTheDocument();
    expect(screen.getByText("Bản trước · 0:26")).toBeInTheDocument();
    expect(screen.queryByText(/Bản dựng thử/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Tải bản trước" })).toHaveAttribute("href", "/api/media/r-1-review");
  });

  it("thời lượng một nguồn: chưa biết độ dài video thì lấy của kịch bản; thanh đầu, thanh đáy và thanh phát cùng một số", async () => {
    await open(timeline("awaiting_human_review"));
    const video = await screen.findByTestId("review-video-player");
    expect(screen.getAllByText("Bản dựng thử · 0:26")).toHaveLength(2); // khung xem + thanh đáy
    expect(screen.getByText(/^0:00 \/ 0:26/)).toBeInTheDocument();
    // Video thật dài khác kịch bản (video giả hoặc máy dựng ra khác): mọi nơi theo video đang xem.
    Object.defineProperty(video, "duration", { configurable: true, value: 21.4 });
    fireEvent.loadedMetadata(video);
    expect(screen.getAllByText("Bản dựng thử · 0:21")).toHaveLength(2);
    expect(screen.getByText(/^0:00 \/ 0:21/)).toBeInTheDocument();
    expect(screen.queryByText(/0:26/)).not.toBeInTheDocument();  });

  it("video đã duyệt: chân màn không có nút tải trùng với 'Video (MP4)' ở cột phải; nhãn ghi 'Bản đã duyệt' (K3 vòng 3)", async () => {
    await open(timeline("approved"), { review: reviewOf("approved") });
    await screen.findByTestId("review-video-player");
    expect(screen.getAllByText("Bản đã duyệt · 0:26")).toHaveLength(2); // khung xem + thanh đáy
    expect(screen.queryByRole("link", { name: "Tải video" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Tải bản xem thử" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Video (MP4)" })).toHaveAttribute("download", "vian-r-1.mp4");
  });

  it("video đã duyệt: hộp tên món ghi 'đã duyệt', khung xem và thanh tua gọi là bản đã duyệt (K3 vòng 3)", async () => {
    await open(timeline("approved"), { review: reviewOf("approved"), claims: [claim({ index: 0, dish_name: "Chả cá lăng", approved: true, blocking: false })] });
    await screen.findByTestId("review-video-player");
    expect(screen.getByText("Video đã duyệt nên chưa đổi được tên món.")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Bản đã duyệt" })).toBeInTheDocument();
    expect(screen.getByLabelText("Thanh tua bản đã duyệt")).toBeInTheDocument();
  });

  it("cột trái có dải mờ báo cuộn khi còn nội dung ở dưới (K3)", async () => {
    const proto = HTMLElement.prototype as unknown as Record<string, unknown>;
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get: () => 900 });
    Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 300 });
    try {
      const { container } = await open(timeline("awaiting_human_review"));
      await screen.findByTestId("review-video-player");
      expect(container.querySelector('[data-testid="build-review"] .grid > div:first-child')).toHaveClass("ed-more-below");
    } finally {
      delete proto.scrollHeight;
      delete proto.clientHeight;
    }
  });

  it("đang phát: nhãn trên khung xem vẫn là thời lượng, không chạy theo giờ đang phát", async () => {
    await open(timeline("awaiting_human_review"));
    const video = await screen.findByTestId("review-video-player");
    Object.defineProperty(video, "currentTime", { configurable: true, value: 7.5 });
    fireEvent.timeUpdate(video);
    expect(screen.getAllByText("Bản dựng thử · 0:26")).toHaveLength(2);
    expect(screen.getByText(/^0:07 \/ 0:26/)).toBeInTheDocument();
  });
});

describe("BuildReview: giọng đọc lấy từ studio (b)", () => {
  it("video có lời đọc: liệt kê giọng của studio, đánh dấu giọng kế hoạch ghi, nghe thử phát file mẫu", async () => {
    const played: string[] = [];
    vi.stubGlobal(
      "Audio",
      class {
        onended: (() => void) | null = null;
        onerror: (() => void) | null = null;
        constructor(public src: string) {}
        play() {
          played.push(this.src);
          return Promise.resolve();
        }
        pause() {}
      }
    );
    await open(timeline("awaiting_human_review", { voiceover: true, profile: "v2" }), { voices: [voice("v1", "Nữ miền Bắc"), voice("v2", "Nam miền Nam")] });
    const items = await screen.findAllByTestId("voice-item");
    expect(items).toHaveLength(2);
    expect(items[1]).toHaveAttribute("data-used", "true");
    expect(within(items[1]).getByText("Giọng của video này")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Nghe thử giọng Nữ miền Bắc" }));
    expect(played).toEqual(["/api/media/sample-v1"]);
    expect(await screen.findByRole("button", { name: "Nghe thử giọng Nữ miền Bắc" })).toHaveTextContent("Đang nghe");
    vi.unstubAllGlobals();
  });

  it("video không có lời đọc: ẩn khối chọn giọng, hiện 'Video không có lời đọc', không hỏi danh sách giọng", async () => {
    await open(timeline("awaiting_human_review", { voiceover: false }));
    expect(await screen.findByText("Video không có lời đọc")).toBeInTheDocument();
    expect(screen.queryByTestId("voice-item")).not.toBeInTheDocument();
    expect(mocked.getVoices).not.toHaveBeenCalled();
    expect(screen.queryByText("Dùng bản ghi âm của bạn")).not.toBeInTheDocument();
  });

  it("studio chưa có giọng nào mà video có lời đọc: nói rõ và vẫn cho tải file ghi âm", async () => {
    await open(timeline(null, { voiceover: true }), { voices: [] });
    expect(await screen.findByText("Chưa có giọng đọc nào trong studio.")).toBeInTheDocument();
    expect(screen.getByText("Dùng bản ghi âm của bạn")).toBeInTheDocument();
  });
});

describe("BuildReview: xác nhận món (c) (g)", () => {
  const needTick = claim({ index: 1, dish_name: "Thịt kho", text: "Thịt kho trứng", human_review: true, blocking: true });

  it("tick món chưa xác nhận đi đúng đường xác nhận của máy chủ (có ghi chú), rồi hiện đã xác nhận", async () => {
    await open(timeline(null), { claims: [claim({ index: 0 }), needTick] });
    mocked.approveClaim.mockResolvedValue([claim({ index: 0 }), { ...needTick, approved: true, blocking: false }]);
    const box = await screen.findByRole("checkbox", { name: "Xác nhận món Thịt kho" });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    await waitFor(() => expect(mocked.approveClaim).toHaveBeenCalledWith("tl-1", 1, { note: expect.stringContaining("tick") }));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Xác nhận món Thịt kho" })).toBeChecked());
    expect(screen.getByText("2/2 đã rõ")).toBeInTheDocument();
  });

  it("còn món chưa xác nhận thì nút Dựng video bị khoá và nói lý do (luật cứng của máy chủ)", async () => {
    await open(timeline(null), { claims: [needTick] });
    expect(await screen.findByRole("button", { name: "Dựng video" })).toBeDisabled();
    expect(screen.getByTestId("render-blockers")).toHaveTextContent("Còn 1 món chưa đánh dấu xác nhận");
  });

  it("sửa tên món khi video đã có bản dựng: hiện 'Cần dựng lại để cập nhật chữ'; chỉ một nút dựng lại, ở đầu cột giữa; không còn cụm 'Tự cập nhật lên chữ'", async () => {
    await open(timeline("rejected"), { claims: [claim({ index: 0 })] });
    mocked.editClaim.mockResolvedValue([claim({ index: 0, dish_name: "Chả cá Lã Vọng", text: "Chả cá Lã Vọng cuốn tay", human_review: true, blocking: true })]);
    expect(screen.queryByTestId("rebuild-notice")).not.toBeInTheDocument();
    const name = await screen.findByRole("textbox", { name: "Tên món 1" });
    fireEvent.change(name, { target: { value: "Chả cá Lã Vọng" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu tên" }));
    await waitFor(() => expect(mocked.editClaim).toHaveBeenCalledWith("tl-1", 0, { text: "Chả cá lăng cuốn tay", dish_name: "Chả cá Lã Vọng" }));
    const notice = await screen.findByTestId("rebuild-notice");
    expect(notice).toHaveTextContent("Cần dựng lại để cập nhật chữ");
    // món vừa sửa chưa được tick nên chưa dựng lại được: nói rõ lý do
    expect(notice).toHaveTextContent("Còn 1 món chưa đánh dấu xác nhận");
    // Một nút duy nhất "Dựng lại bản mới" ở đầu cột giữa (bị khoá vì còn món chưa đánh dấu); hộp vàng không có nút trùng (U-polish mục 14).
    expect(within(notice).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Dựng lại/ })).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Dựng lại bản mới" })).toBeDisabled();
    expect(screen.queryByText(/Tự cập nhật lên chữ/)).not.toBeInTheDocument();
  });

  it("chưa có bản dựng thì đổi tên món không đòi dựng lại (nút Dựng video đã là việc kế tiếp)", async () => {
    await open(timeline(null), { claims: [claim({ index: 0 })] });
    mocked.editClaim.mockResolvedValue([claim({ index: 0, dish_name: "Nem", human_review: true, blocking: true })]);
    fireEvent.change(await screen.findByRole("textbox", { name: "Tên món 1" }), { target: { value: "Nem" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu tên" }));
    await waitFor(() => expect(mocked.editClaim).toHaveBeenCalled());
    expect(screen.queryByTestId("rebuild-notice")).not.toBeInTheDocument();
  });

  it("bản dựng đang chờ duyệt thì món bị đóng băng (máy chủ không cho đổi) và nói cách đổi", async () => {
    await open(timeline("awaiting_human_review"), { claims: [needTick] });
    const box = await screen.findByRole("checkbox", { name: "Xác nhận món Thịt kho" });
    expect(box).toBeDisabled();
    expect(screen.getByRole("textbox", { name: "Tên món 1" })).toBeDisabled();
    expect(screen.getByText(/bấm “Yêu cầu sửa”/)).toBeInTheDocument();
  });
});

describe("BuildReview: duyệt khi còn món chưa rõ (d)", () => {
  it("không khoá Duyệt; chỉ nhắc 'Còn N món chưa rõ: món này sẽ không có tên trên video'", async () => {
    await open(timeline("awaiting_human_review"), { claims: [claim({ index: 0 }), claim({ index: 1, dish_name: null, text: "Món gì đó", human_review: true, blocking: true })] });
    mocked.approveReview.mockResolvedValue({ job_id: null } as never);
    fireEvent.click(await screen.findByRole("button", { name: "Duyệt bản này" }));
    expect(screen.getByTestId("unclear-dish-warning")).toHaveTextContent("Còn 1 món chưa rõ: món này sẽ không có tên trên video.");
    const send = screen.getByRole("button", { name: "Chốt duyệt video này" });
    expect(send).toBeEnabled();
    fireEvent.click(send);
    await waitFor(() => expect(mocked.approveReview).toHaveBeenCalledWith("r-1", {}));
  });

  it("mọi món đã rõ thì không có lời nhắc", async () => {
    await open(timeline("awaiting_human_review"), { claims: [claim({ index: 0 })] });
    fireEvent.click(await screen.findByRole("button", { name: "Duyệt bản này" }));
    expect(screen.queryByTestId("unclear-dish-warning")).not.toBeInTheDocument();
  });
});

describe("BuildReview: yêu cầu sửa (e)", () => {
  it("chip lý do: không có 'Nhạc át lời đọc', có 'Chữ khó đọc'", async () => {
    await open(timeline("awaiting_human_review", { voiceover: true }), { voices: [voice("v1", "Nữ")] });
    const group = await screen.findByRole("group", { name: "Lý do cần sửa" });
    const names = within(group).getAllByRole("button").map((button) => button.textContent);
    expect(names).not.toContain("Nhạc át lời đọc");
    expect(names).toContain("Chữ khó đọc");
    expect(names).toContain("Giọng đọc chưa tự nhiên");
  });

  it("video không có lời đọc thì không có chip về giọng đọc", async () => {
    await open(timeline("awaiting_human_review", { voiceover: false }));
    const group = await screen.findByRole("group", { name: "Lý do cần sửa" });
    expect(within(group).queryByRole("button", { name: "Giọng đọc chưa tự nhiên" })).not.toBeInTheDocument();
  });

  it("nút gửi khoá tới khi có ít nhất một lý do hoặc chữ ghi; gửi lên cả lý do lẫn chữ", async () => {
    await open(timeline("awaiting_human_review"));
    mocked.reviseReview.mockResolvedValue({ job_id: null } as never);
    const send = await screen.findByRole("button", { name: "Gửi yêu cầu sửa" });
    expect(send).toBeDisabled();
    expect(screen.getByText("Cần chọn ít nhất 1 lý do hoặc ghi nội dung trước khi gửi.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Chữ khó đọc" }));
    expect(send).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Chữ khó đọc" }));
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Ghi cụ thể chỗ cần sửa"), { target: { value: "Cảnh 9 sai tên" } });
    expect(send).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Sai tên món" }));
    fireEvent.click(send);
    await waitFor(() => expect(mocked.reviseReview).toHaveBeenCalledWith("r-1", { notes: "Lý do: Sai tên món.\nCảnh 9 sai tên" }));
  });
});

describe("BuildReview: nút Tiếng (f)", () => {
  it("video im (không lời đọc, không giữ tiếng gốc): không có nút Tiếng", async () => {
    await open(timeline("awaiting_human_review", { voiceover: false, keepSource: false }));
    await screen.findByTestId("review-video-player");
    expect(screen.queryByRole("button", { name: "Bật hoặc tắt tiếng" })).not.toBeInTheDocument();
  });

  it("giữ tiếng gốc: có nút, bấm đổi Bật / Tắt", async () => {
    await open(timeline("awaiting_human_review", { voiceover: false, keepSource: true }));
    const button = await screen.findByRole("button", { name: "Bật hoặc tắt tiếng" });
    expect(button).toHaveTextContent("Tiếng: Bật");
    fireEvent.click(button);
    expect(button).toHaveTextContent("Tiếng: Tắt");
  });

  it("có lời đọc nhưng máy dựng báo đã bỏ lời đọc: không có nút Tiếng", async () => {
    await open(timeline("awaiting_human_review", { voiceover: true }), {
      voices: [voice("v1", "Nữ")],
      review: reviewOf("awaiting_human_review", { warnings: ["voiceover_no_voice: no active voice profile; rendered without it"] }),
    });
    await screen.findByTestId("review-video-player");
    expect(screen.queryByRole("button", { name: "Bật hoặc tắt tiếng" })).not.toBeInTheDocument();
  });
});

describe("BuildReview: các việc còn lại của màn cũ", () => {
  it("đã duyệt: hiện Tải về với video, chú thích, ảnh bìa", async () => {
    await open(timeline("approved"));
    expect(await screen.findByRole("region", { name: "Tải về" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Video (MP4)" })).toHaveAttribute("download", "vian-r-1.mp4");
    expect(screen.getByRole("link", { name: "Chú thích" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Duyệt bản này" })).not.toBeInTheDocument();
  });

  it("Quay lại chỉnh cảnh và Mở AI báo đổi màn con", async () => {
    const { onOpenView } = await open(timeline("awaiting_human_review"), {
      review: reviewOf("awaiting_human_review", { warnings: ["text_overflow: chữ tràn"] }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Quay lại chỉnh cảnh" }));
    expect(onOpenView).toHaveBeenCalledWith("canh");
    fireEvent.click(await screen.findByRole("button", { name: "Mở AI báo" }));
    expect(onOpenView).toHaveBeenCalledWith("ai-bao");
  });

  it("từ chối cần lý do rồi gọi API từ chối", async () => {
    await open(timeline("awaiting_human_review"));
    mocked.rejectReview.mockResolvedValue({ job_id: null } as never);
    fireEvent.click(await screen.findByRole("button", { name: "Từ chối video này" }));
    const send = screen.getByRole("button", { name: "Xác nhận từ chối" });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Lý do từ chối (bắt buộc)"), { target: { value: "Không hợp" } });
    fireEvent.click(send);
    await waitFor(() => expect(mocked.rejectReview).toHaveBeenCalledWith("r-1", { notes: "Không hợp" }));
  });

  it("nút Báo sai mở hộp Báo sai", async () => {
    mocked.getMenuItems.mockResolvedValue([] as never);
    await open(timeline("awaiting_human_review"));
    fireEvent.click(await screen.findByRole("button", { name: "Báo sai" }));
    expect(await screen.findByRole("dialog", { name: "Báo sai" })).toBeInTheDocument();
  });

  it("không lộ từ cấm hay mã kỹ thuật ở các trạng thái chính", async () => {
    for (const status of [null, "awaiting_human_review", "approved", "failed"] as const) {
      const { container, unmount } = await open(timeline(status, { voiceover: true }), { voices: [voice("v1", "Nữ")], claims: [claim({ index: 0 })] });
      await act(async () => {});
      await screen.findByTestId("build-review");
      await waitFor(() => expect(screen.queryByText(/Đang tải video/)).not.toBeInTheDocument());
      expectNoBannedWords(container);
      expectNoTechnicalCode(container);
      unmount();
    }
  });
});

describe("BuildReview: gợi ý hiệu ứng 3D (J3-web)", () => {
  const suggestions = (over: Partial<api.Suggestions3dOut> = {}): api.Suggestions3dOut => ({
    timeline_id: "tl-1",
    asked: false,
    cost_label: "Miễn phí, chạy tại máy",
    suggestions: [],
    copy_timeline_id: null,
    mode: "copy",
    storyboard_approved: false,
    script_approved: false,
    invalidated_renders: [],
    ...over,
  });

  it("video đã duyệt: có khối Gợi ý hiệu ứng 3D, Xin gợi ý hỏi đúng video này", async () => {
    mocked.getSuggestions3d.mockResolvedValue(suggestions());
    mocked.askSuggestions3d.mockResolvedValue(
      suggestions({ asked: true, suggestions: [{ index: 0, clip_index: 0, kind: "overlay_3d", effect: "sparks2", label: "Tia lửa theo nhịp đảo", reason: "Cảnh đảo chảo.", status: "new", cost_label: "Miễn phí, chạy tại máy" }] })
    );
    await open(timeline("approved"));
    fireEvent.click(await screen.findByRole("button", { name: "Xin gợi ý" }));
    await waitFor(() => expect(mocked.askSuggestions3d).toHaveBeenCalledWith("tl-1"));
    expect(await screen.findByText("Tia lửa theo nhịp đảo")).toBeInTheDocument();
  });

  it("video chưa duyệt: không có khối, không hỏi máy chủ", async () => {
    await open(timeline("awaiting_human_review"));
    await screen.findByTestId("build-review");
    expect(screen.queryByRole("heading", { name: "Gợi ý hiệu ứng 3D" })).not.toBeInTheDocument();
    expect(mocked.getSuggestions3d).not.toHaveBeenCalled();
  });

  it("máy chủ từ chối hỏi (409): khối biến mất", async () => {
    mocked.getSuggestions3d.mockResolvedValue(suggestions());
    mocked.askSuggestions3d.mockRejectedValue(Object.assign(new Error("Hiệu ứng 3D chưa được bật trên máy này."), { status: 409, code: "threejs_off" }));
    await open(timeline("approved"));
    fireEvent.click(await screen.findByRole("button", { name: "Xin gợi ý" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Gợi ý hiệu ứng 3D" })).not.toBeInTheDocument());
  });
});
