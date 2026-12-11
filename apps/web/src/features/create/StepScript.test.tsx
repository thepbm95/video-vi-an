import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import StepScript from "./StepScript";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const voiced = { enabled: true, script: "Cơm nóng, canh ngọt.", voice_profile_id: null, start_ms: 1000, max_duration_ms: 6000 };
const detail = (over: Partial<api.TimelineDetail> = {}, voiceover: Record<string, unknown> | null = null): api.TimelineDetail => ({
  id: "tl-2",
  concept_id: "concept-2",
  script_id: "sc-2",
  title: "Chả cá lăng nướng than",
  hook: "Một miếng là nhớ mãi",
  caption: "Chả cá lăng Vị An",
  hashtags: [],
  duration_ms: 12000,
  validation_status: "valid",
  needs_claim_review: false,
  featured: false,
  created_at: "2026-11-06T03:00:00Z",
  render_id: null,
  render_status: null,
  data: voiceover ? { tracks: { text: [], audio: { voiceover } } } : { tracks: { text: [] } },
  lineage: { timeline_id: "tl-2", clips: [] },
  ...over,
});
const blocking: api.ClaimView = {
  index: 0,
  text: "Món Chả Cá Lăng nướng than hoa cổ truyền",
  kind: "dish_name",
  dish_name: "Chả Cá Lăng",
  evidence: [],
  human_review: true,
  approved: false,
  blocking: true,
};
const menu = [{ id: "m1", canonical_name: "Chả Cá Lăng", aliases: [], status: "verified" }] as api.MenuItemOut[];
const renderJob = { id: "job-render-1", kind: "render_preview", status: "queued", attempt: 0, max_attempts: 3, created_at: "2026-11-06T03:20:00Z" } as api.JobOut;
const audioFile = () => new File(["ID3xxxx"], "loi-doc.mp3", { type: "audio/mpeg" });

// Mocks are set BEFORE render: effects call the API during the first render.
const setup = (
  d: api.TimelineDetail,
  claims: api.ClaimView[] = [],
  menuItems: api.MenuItemOut[] | "pending" | "failed" = menu
) => {
  vi.mocked(api.getTimelineDetail).mockResolvedValue(d);
  vi.mocked(api.getClaims).mockResolvedValue(claims);
  if (menuItems === "pending") vi.mocked(api.getMenuItems).mockReturnValue(new Promise(() => undefined));
  else if (menuItems === "failed") vi.mocked(api.getMenuItems).mockRejectedValue(new Error("network"));
  else vi.mocked(api.getMenuItems).mockResolvedValue(menuItems);
  vi.mocked(api.renderScript).mockResolvedValue(renderJob);
  const onRenderQueued = vi.fn();
  const view = render(<StepScript timelineId="tl-2" onRenderQueued={onRenderQueued} onOpenRender={vi.fn()} />);
  return { onRenderQueued, ...view };
};
const renderButton = () => screen.getByRole("button", { name: "Dựng video" });

describe("StepScript (bước ③ Xem kịch bản)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("LUẬT CỨNG: món chưa xác thực khoá nút Dựng video; lý do ghi ngay dưới nút, không ở tooltip", async () => {
    setup(detail(), [blocking]);
    const button = await screen.findByRole("button", { name: "Dựng video" });
    expect(button).toBeDisabled();
    expect(button).not.toHaveAttribute("title");
    expect(within(screen.getByTestId("render-blockers")).getByText("Còn 1 món cần xác nhận ở trên")).toBeInTheDocument();
  });

  it("LUẬT CỨNG: xác nhận món bằng ghi chú người gõ mới mở khoá; không tự dựng, chỉ dựng khi bấm", async () => {
    let approved = false;
    const { onRenderQueued } = setup(detail(), [blocking]);
    vi.mocked(api.getClaims).mockImplementation(async () => [{ ...blocking, approved }]);
    vi.mocked(api.approveClaim).mockImplementation(async () => {
      approved = true;
      return [{ ...blocking, approved: true }];
    });
    fireEvent.click(await screen.findByRole("button", { name: "Đúng: Chả Cá Lăng" }));
    fireEvent.change(screen.getByLabelText("Ghi chú của bạn (bắt buộc)"), {
      target: { value: "Bếp trưởng xác nhận có cá lăng tươi" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận" }));
    await waitFor(() =>
      expect(api.approveClaim).toHaveBeenCalledWith("tl-2", 0, { note: "Bếp trưởng xác nhận có cá lăng tươi" })
    );
    await waitFor(() => expect(renderButton()).toBeEnabled());
    expect(api.renderScript).not.toHaveBeenCalled();
    fireEvent.click(renderButton());
    await waitFor(() => expect(api.renderScript).toHaveBeenCalledWith("sc-2"));
    expect(onRenderQueued).toHaveBeenCalledWith(renderJob);
  });

  it("LUẬT CỨNG: sửa tên món xong vẫn phải xác nhận bằng ghi chú trước khi dựng", async () => {
    setup(detail(), [blocking]);
    vi.mocked(api.editClaim).mockResolvedValue([blocking]);
    fireEvent.click(await screen.findByRole("button", { name: "Sửa tên: Chả Cá Lăng" }));
    fireEvent.change(screen.getByLabelText("Tên món"), { target: { value: "Chả cá lăng" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(api.editClaim).toHaveBeenCalled());
    expect(renderButton()).toBeDisabled();
    expect(api.approveClaim).not.toHaveBeenCalled();
  });

  it("ý tưởng cần xác nhận khoá dựng tới khi bấm Đồng ý kèm lý do", async () => {
    let status: api.TimelineValidationStatus = "human_review";
    let report: Record<string, unknown> = { concept_human_review: true };
    setup(detail({ validation_status: "human_review", validation_report: report }));
    vi.mocked(api.getTimelineDetail).mockImplementation(async () => detail({ validation_status: status, validation_report: report }));
    vi.mocked(api.approveConceptReview).mockImplementation(async () => {
      status = "valid";
      report = { concept_human_review: true, concept_review: { by: "u1" } };
      return { ok: true };
    });
    expect(await screen.findByText("Cần bấm “Đồng ý” cho ý tưởng ở trên")).toBeInTheDocument();
    expect(renderButton()).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý" }));
    fireEvent.change(screen.getByLabelText("Lý do của bạn (bắt buộc)"), { target: { value: "Đúng định vị" } });
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận đồng ý" }));
    await waitFor(() => expect(renderButton()).toBeEnabled());
  });

  it("ý tưởng AI chưa chắc: hiện lý do AI ghi; Không hợp, báo sai mở Báo sai đã chọn Ý tưởng không hợp", async () => {
    const report = { concept_human_review: true, concept_review_reason: "Món này chưa có trong menu đã duyệt." };
    setup(detail({ validation_status: "human_review", validation_report: report }));
    expect(await screen.findByText(/Lý do: Món này chưa có trong menu đã duyệt\./)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Không hợp, báo sai" }));
    const dialog = await screen.findByRole("dialog", { name: "Báo sai" });
    expect(within(dialog).getByRole("button", { name: "Ý tưởng không hợp" })).toHaveAttribute("aria-pressed", "true");
    expect(within(dialog).queryByRole("button", { name: "Gửi và làm lại" })).toBeNull();
    // the question and the lock stay: nobody agreed
    expect(api.approveConceptReview).not.toHaveBeenCalled();
    expect(renderButton()).toBeDisabled();
  });

  it("Báo sai mở từ nút chung vẫn chưa chọn loại lỗi nào", async () => {
    const report = { concept_human_review: true };
    setup(detail({ validation_status: "human_review", validation_report: report }));
    await screen.findByRole("button", { name: "Không hợp, báo sai" });
    fireEvent.click(screen.getByRole("button", { name: "Báo sai" }));
    const dialog = await screen.findByRole("dialog", { name: "Báo sai" });
    expect(within(dialog).getByRole("button", { name: "Ý tưởng không hợp" })).toHaveAttribute("aria-pressed", "false");
  });

  it("LUẬT CỨNG: chưa có menu đã duyệt thì không dựng được, có đường dẫn tới Cài đặt", async () => {
    setup(detail(), [], []);
    await waitFor(() => expect(screen.getByText("Chưa có menu đã duyệt")).toBeInTheDocument());
    expect(renderButton()).toBeDisabled();
    expect(screen.getByRole("link", { name: "Mở Cài đặt > Menu món" })).toHaveAttribute("href", "/settings#menu");
  });

  it("LUẬT CỨNG: bấm Dựng video hai lần chỉ gửi một yêu cầu; lỗi thì mở khoá và nói lý do dễ hiểu", async () => {
    const { onRenderQueued } = setup(detail());
    await waitFor(() => expect(renderButton()).toBeEnabled());
    const button = renderButton();
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(onRenderQueued).toHaveBeenCalledTimes(1));
    expect(api.renderScript).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Đã gửi yêu cầu dựng" })).toBeDisabled();
  });

  it("dựng bị từ chối (409) thì mở khoá để thử lại", async () => {
    setup(detail());
    vi.mocked(api.renderScript).mockRejectedValue(
      Object.assign(new Error("Bản nháp này đang được dựng; chờ dựng xong (xem Tiến độ tác vụ)"), { code: "render_in_progress" })
    );
    await waitFor(() => expect(renderButton()).toBeEnabled());
    fireEvent.click(renderButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("Video này đang được dựng; chờ dựng xong rồi mới dựng lại.");
    expect(renderButton()).toBeEnabled();
  });

  it("LUẬT CỨNG: hai cú bấm liền nhau trước khi giao diện kịp vẽ lại vẫn chỉ gửi một yêu cầu", async () => {
    let finish: (job: api.JobOut) => void = () => undefined;
    setup(detail());
    vi.mocked(api.renderScript).mockImplementation(() => new Promise<api.JobOut>((resolve) => (finish = resolve)));
    await waitFor(() => expect(renderButton()).toBeEnabled());
    const button = renderButton();
    act(() => {
      button.click();
      button.click();
    });
    expect(api.renderScript).toHaveBeenCalledTimes(1);
    await act(async () => finish(renderJob));
  });

  it("kịch bản bị đánh dấu chưa hợp lệ hoặc chưa kiểm tra vẫn dựng được (máy kiểm tra lại khi dựng, như trang cũ)", async () => {
    for (const status of ["invalid", "pending"] as const) {
      const { unmount } = setup(detail({ validation_status: status }));
      await waitFor(() => expect(renderButton()).toBeEnabled());
      expect(screen.queryByTestId("render-blockers")).toBeNull();
      unmount();
    }
  });


  it("human_review chỉ vì một món bị đánh dấu (ý tưởng không bị đánh dấu): không hiện dòng Đồng ý cho ý tưởng", async () => {
    setup(detail({ validation_status: "human_review", validation_report: { claims: [] } }), [{ ...blocking, approved: true }]);
    await waitFor(() => expect(renderButton()).toBeEnabled());
    expect(screen.queryByText("Cần bấm “Đồng ý” cho ý tưởng ở trên")).toBeNull();
    expect(screen.queryByTestId("confirm-idea")).toBeNull();
  });

  describe("kiểm tra menu: khoá khi chưa biết, không mở khi lỗi", () => {
    it("đang kiểm tra menu: nút khoá, ghi 'Đang kiểm tra menu…'", async () => {
      setup(detail(), [], "pending");
      const button = await screen.findByRole("button", { name: "Dựng video" });
      expect(button).toBeDisabled();
      expect(within(screen.getByTestId("render-blockers")).getByText("Đang kiểm tra menu…")).toBeInTheDocument();
    });

    it("kiểm tra menu lỗi: nút khoá, có nút kiểm tra lại; kiểm tra lại được thì mở khoá", async () => {
      setup(detail(), [], "failed");
      expect(await screen.findByText("Chưa kiểm tra được menu. Thử lại.")).toBeInTheDocument();
      expect(renderButton()).toBeDisabled();
      vi.mocked(api.getMenuItems).mockResolvedValue(menu);
      fireEvent.click(screen.getByRole("button", { name: "Kiểm tra lại menu" }));
      await waitFor(() => expect(renderButton()).toBeEnabled());
      expect(screen.queryByText("Chưa kiểm tra được menu. Thử lại.")).toBeNull();
    });

    it("menu có món đã duyệt: mở khoá (khi các điều kiện khác đủ)", async () => {
      setup(detail());
      await waitFor(() => expect(renderButton()).toBeEnabled());
    });
  });

  describe("sau khi dựng bị từ chối, và tải lại lỗi", () => {
    it("dựng bị từ chối (409 claims_need_review) thì tải lại kịch bản và món để cổng hiển thị đúng", async () => {
      setup(detail());
      await waitFor(() => expect(renderButton()).toBeEnabled());
      expect(api.getClaims).toHaveBeenCalledTimes(1);
      const stale = { ...blocking, approved: false };
      vi.mocked(api.getClaims).mockResolvedValue([stale]);
      vi.mocked(api.renderScript).mockRejectedValue(Object.assign(new Error("x"), { code: "claims_need_review" }));
      fireEvent.click(renderButton());
      await waitFor(() => expect(api.getClaims).toHaveBeenCalledTimes(2));
      expect(api.getTimelineDetail).toHaveBeenCalledTimes(2);
      await waitFor(() => expect(renderButton()).toBeDisabled());
      expect(screen.getByText("Còn 1 món cần xác nhận ở trên")).toBeInTheDocument();
    });

    it("tải lại lỗi sau lần tải đầu thành công: vẫn hiện thông báo lỗi trên trang", async () => {
      setup(detail());
      await waitFor(() => expect(renderButton()).toBeEnabled());
      vi.mocked(api.getTimelineDetail).mockRejectedValue(new Error("Mất kết nối máy chủ"));
      vi.mocked(api.renderScript).mockRejectedValue(Object.assign(new Error("x"), { code: "claims_need_review" }));
      fireEvent.click(renderButton());
      expect(await screen.findByText("Mất kết nối máy chủ")).toBeInTheDocument();
    });
  });

  describe("lời đọc và file ghi âm", () => {
    it("tải file ghi âm rồi dựng thì gửi voiceover_upload_id", async () => {
      setup(detail({}, voiced));
      vi.mocked(api.uploadVoiceover).mockResolvedValue({ upload_id: "up-1", size: 7 });
      fireEvent.click(await screen.findByLabelText("Tải file ghi âm"));
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      expect(await screen.findByText("Đã tải: loi-doc.mp3")).toBeInTheDocument();
      expect(api.uploadVoiceover).toHaveBeenCalledWith("tl-2", expect.any(File));
      fireEvent.click(renderButton());
      await waitFor(() => expect(api.renderScript).toHaveBeenCalledWith("sc-2", { voiceover_upload_id: "up-1" }));
    });

    it("không tải file thì không gửi voiceover_upload_id", async () => {
      setup(detail({}, voiced));
      await waitFor(() => expect(renderButton()).toBeEnabled());
      fireEvent.click(renderButton());
      await waitFor(() => expect(api.renderScript).toHaveBeenCalled());
      expect(vi.mocked(api.renderScript).mock.calls[0]).toEqual(["sc-2"]);
    });

    it("tải file lỗi: hiện lỗi, không gửi id", async () => {
      setup(detail({}, voiced));
      vi.mocked(api.uploadVoiceover).mockRejectedValue(new Error("File ghi âm quá lớn"));
      fireEvent.click(await screen.findByLabelText("Tải file ghi âm"));
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      expect(await screen.findByRole("alert")).toHaveTextContent("File ghi âm quá lớn");
      fireEvent.click(renderButton());
      await waitFor(() => expect(api.renderScript).toHaveBeenCalled());
      expect(vi.mocked(api.renderScript).mock.calls[0]).toEqual(["sc-2"]);
    });

    it("sửa lời đọc làm file ghi âm cũ không còn được gửi", async () => {
      setup(detail({}, voiced));
      vi.mocked(api.uploadVoiceover).mockResolvedValue({ upload_id: "up-1", size: 7 });
      vi.mocked(api.editTimelineText).mockResolvedValue(detail({}, { ...voiced, script: "Phở nóng, nước trong." }));
      fireEvent.click(await screen.findByLabelText("Tải file ghi âm"));
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      await screen.findByText("Đã tải: loi-doc.mp3");
      fireEvent.change(screen.getByLabelText("Lời đọc"), { target: { value: "Phở nóng, nước trong." } });
      fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
      await waitFor(() => expect(screen.queryByText("Đã tải: loi-doc.mp3")).toBeNull());
      fireEvent.click(renderButton());
      await waitFor(() => expect(api.renderScript).toHaveBeenCalled());
      expect(vi.mocked(api.renderScript).mock.calls[0]).toEqual(["sc-2"]);
    });

    it("sửa lời đọc sau khi đã tải file: báo file cũ vẫn được máy dùng; tải file mới thì hết báo", async () => {
      const stale = "File ghi âm đã tải trước đó vẫn sẽ được dùng; hãy tải file mới cho lời đọc đã sửa.";
      setup(detail({}, voiced));
      vi.mocked(api.uploadVoiceover)
        .mockResolvedValueOnce({ upload_id: "up-1", size: 7 })
        .mockResolvedValueOnce({ upload_id: "up-2", size: 7 });
      vi.mocked(api.editTimelineText).mockResolvedValue(detail({}, { ...voiced, script: "Phở nóng, nước trong." }));
      fireEvent.click(await screen.findByLabelText("Tải file ghi âm"));
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      await screen.findByText("Đã tải: loi-doc.mp3");
      expect(screen.queryByText(stale)).toBeNull();
      fireEvent.change(screen.getByLabelText("Lời đọc"), { target: { value: "Phở nóng, nước trong." } });
      fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
      const section = screen.getByRole("region", { name: "Ghi âm lời đọc" });
      expect(await within(section).findByText(stale)).toBeInTheDocument();
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      await screen.findByText("Đã tải: loi-doc.mp3");
      expect(screen.queryByText(stale)).toBeNull();
      fireEvent.click(renderButton());
      await waitFor(() => expect(api.renderScript).toHaveBeenCalledWith("sc-2", { voiceover_upload_id: "up-2" }));
    });

    it("sửa lời đọc khi chưa tải file nào: không báo về file cũ", async () => {
      setup(detail({}, voiced));
      vi.mocked(api.editTimelineText).mockResolvedValue(detail({}, { ...voiced, script: "Phở nóng, nước trong." }));
      fireEvent.change(await screen.findByLabelText("Lời đọc"), { target: { value: "Phở nóng, nước trong." } });
      fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
      await waitFor(() => expect(api.editTimelineText).toHaveBeenCalled());
      await waitFor(() => expect(screen.getByLabelText("Lời đọc")).toHaveValue("Phở nóng, nước trong."));
      expect(screen.queryByText(/vẫn sẽ được dùng/)).toBeNull();
    });

    it("đang tải file ghi âm thì khoá cả hai lựa chọn; tải xong thì mở", async () => {
      let finish: (v: { upload_id: string; size: number }) => void = () => undefined;
      setup(detail({}, voiced));
      vi.mocked(api.uploadVoiceover).mockImplementation(() => new Promise((resolve) => (finish = resolve)));
      fireEvent.click(await screen.findByLabelText("Tải file ghi âm"));
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      await waitFor(() => expect(screen.getByLabelText("Không tải file ghi âm")).toBeDisabled());
      expect(screen.getByLabelText("Tải file ghi âm")).toBeDisabled();
      await act(async () => finish({ upload_id: "up-1", size: 7 }));
      expect(screen.getByLabelText("Không tải file ghi âm")).toBeEnabled();
      expect(screen.getByLabelText("Tải file ghi âm")).toBeEnabled();
    });

    it("có file ghi âm cũng không mở khoá khi còn món chưa xác nhận", async () => {
      setup(detail({}, voiced), [blocking]);
      vi.mocked(api.uploadVoiceover).mockResolvedValue({ upload_id: "up-1", size: 7 });
      fireEvent.click(await screen.findByLabelText("Tải file ghi âm"));
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      await screen.findByText("Đã tải: loi-doc.mp3");
      expect(renderButton()).toBeDisabled();
    });


    it("đang tải file ghi âm thì khoá Dựng video, ghi lý do dưới nút; tải xong thì mở", async () => {
      let finish: (v: { upload_id: string; size: number }) => void = () => undefined;
      setup(detail({}, voiced));
      vi.mocked(api.uploadVoiceover).mockImplementation(() => new Promise((resolve) => (finish = resolve)));
      await waitFor(() => expect(renderButton()).toBeEnabled());
      fireEvent.click(screen.getByLabelText("Tải file ghi âm"));
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      await waitFor(() => expect(renderButton()).toBeDisabled());
      expect(within(screen.getByTestId("render-blockers")).getByText("Đang tải file ghi âm…")).toBeInTheDocument();
      fireEvent.click(renderButton());
      expect(api.renderScript).not.toHaveBeenCalled();
      await act(async () => finish({ upload_id: "up-1", size: 7 }));
      await waitFor(() => expect(renderButton()).toBeEnabled());
      fireEvent.click(renderButton());
      await waitFor(() => expect(api.renderScript).toHaveBeenCalledWith("sc-2", { voiceover_upload_id: "up-1" }));
    });

    it("tải file lần hai lỗi: giữ file đã tải lần đầu, vẫn hiện lỗi, và gửi id cũ", async () => {
      setup(detail({}, voiced));
      vi.mocked(api.uploadVoiceover)
        .mockResolvedValueOnce({ upload_id: "up-1", size: 7 })
        .mockRejectedValueOnce(new Error("File ghi âm quá lớn"));
      fireEvent.click(await screen.findByLabelText("Tải file ghi âm"));
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      await screen.findByText("Đã tải: loi-doc.mp3");
      fireEvent.change(screen.getByLabelText(/file ghi âm lời đọc/i), { target: { files: [audioFile()] } });
      expect(await screen.findByRole("alert")).toHaveTextContent("File ghi âm quá lớn");
      expect(screen.getByText("Đã tải: loi-doc.mp3")).toBeInTheDocument();
      fireEvent.click(renderButton());
      await waitFor(() => expect(api.renderScript).toHaveBeenCalledWith("sc-2", { voiceover_upload_id: "up-1" }));
    });

    it("kịch bản không có lời đọc thì không có chỗ tải file", async () => {
      setup(detail({}, { ...voiced, enabled: false, script: null, start_ms: null }));
      expect(await screen.findByText("Kịch bản này không có lời đọc.")).toBeInTheDocument();
      expect(screen.queryByLabelText("Tải file ghi âm")).toBeNull();
    });
  });

  it("không có chữ kỹ thuật ở bước Xem kịch bản", async () => {
    const { container } = setup(detail({}, voiced), [blocking]);
    await screen.findByRole("button", { name: "Dựng video" });
    expectNoBannedWords(container);
  });

  it("Báo sai mở hộp ngay trên bước ③; Gửi và làm lại chuyển sang theo dõi việc viết lại", async () => {
    const job = { id: "job-redo-1", kind: "concept_generate", status: "queued", attempt: 0, max_attempts: 3, created_at: "2026-11-07T03:00:00Z" } as api.JobOut;
    vi.mocked(api.getTimelineDetail).mockResolvedValue(detail());
    vi.mocked(api.getClaims).mockResolvedValue([]);
    vi.mocked(api.getMenuItems).mockResolvedValue(menu);
    vi.mocked(api.reportTimeline).mockResolvedValue({ feedback: { id: "fb-1" } as api.FeedbackOut, job, deleted: false });
    const onRedoQueued = vi.fn();
    render(<StepScript timelineId="tl-2" onRenderQueued={vi.fn()} onOpenRender={vi.fn()} onRedoQueued={onRedoQueued} />);
    fireEvent.click(await screen.findByRole("button", { name: "Báo sai" }));
    const dialog = screen.getByRole("dialog", { name: "Báo sai" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Khác" }));
    fireEvent.change(within(dialog).getByLabelText("Lý do (bắt buộc)"), { target: { value: "Nhịp chậm" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Gửi và làm lại" }));
    await waitFor(() => expect(onRedoQueued).toHaveBeenCalledWith("concept-2", job));
    expect(api.renderScript).not.toHaveBeenCalled(); // LUẬT CỨNG: báo sai không tự dựng
  });
});
