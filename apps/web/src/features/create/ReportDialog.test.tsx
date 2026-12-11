import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ReportDialog from "./ReportDialog";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const clip = (index: number, sceneId: string, dishes: string[] = []): api.LineageClip => ({
  index,
  scene_id: sceneId,
  timeline_in_ms: index * 2000,
  source_in_ms: 0,
  source_out_ms: 2000,
  duration_ms: 2000,
  layout: "single",
  panels: [],
  scene: { id: sceneId, start_ms: 0, end_ms: 2000, keyframe_urls: [], transcript: null, dishes, owner_confirmed: false, has_source_text: false },
  source: null,
});
const detail = (over: Partial<api.TimelineDetail> = {}): api.TimelineDetail => ({
  id: "tl-2",
  concept_id: "concept-2",
  script_id: "sc-2",
  title: "Canh chua cá lóc",
  hook: "Chua thanh",
  caption: "Canh chua Vị An",
  hashtags: [],
  duration_ms: 6000,
  validation_status: "valid",
  needs_claim_review: false,
  featured: false,
  created_at: "2026-11-07T03:00:00Z",
  render_id: null,
  render_status: null,
  data: {},
  lineage: { timeline_id: "tl-2", clips: [clip(0, "s1", ["Cá kho tộ"]), clip(1, "s2"), clip(2, "s1", ["Cá kho tộ"])] },
  ...over,
});
const menu = [
  { id: "m1", canonical_name: "Canh chua cá lóc", aliases: [], status: "verified" },
  { id: "m2", canonical_name: "Cá kho tộ", aliases: [], status: "verified" },
] as api.MenuItemOut[];
const lesson = { id: "fb-1", created_at: "2026-11-07T03:00:00Z", created_by: "Nguoi dung A", kind: "other", reason: "x", active: true, scenes: [] } as api.FeedbackOut;
const job = { id: "job-redo-1", kind: "concept_generate", status: "queued", attempt: 0, max_attempts: 3, created_at: "2026-11-07T03:00:00Z" } as api.JobOut;

const open = (d: api.TimelineDetail = detail()) => {
  const handlers = { onClose: vi.fn(), onRedoQueued: vi.fn(), onDeleted: vi.fn(), onSent: vi.fn() };
  const view = render(<ReportDialog detail={d} {...handlers} />);
  return { ...handlers, ...view };
};
const send = (name: string) => screen.getByRole("button", { name });

describe("ReportDialog (Báo sai)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getMenuItems).mockResolvedValue(menu);
    vi.mocked(api.reportTimeline).mockResolvedValue({ feedback: lesson, job: null, deleted: false });
  });

  it("chưa gửi được khi thiếu loại lỗi, lý do, cảnh hoặc món đúng; đếm ký tự lý do", async () => {
    open();
    expect(send("Chỉ gửi")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: "Canh chua" } });
    expect(screen.getByText("9/1000 ký tự")).toBeInTheDocument();
    expect(screen.getByText("Chọn ít nhất một cảnh sai")).toBeInTheDocument();
    expect(send("Chỉ gửi")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 1" }));
    expect(screen.getByText("Đang được coi là: Cá kho tộ")).toBeInTheDocument();
    expect(send("Chỉ gửi")).toBeDisabled();
    await screen.findByRole("option", { name: "Canh chua cá lóc" });
    fireEvent.change(screen.getByLabelText("Món đúng của cảnh 1"), { target: { value: "Canh chua cá lóc" } });
    expect(send("Chỉ gửi")).toBeEnabled();
  });

  it("một cảnh dùng hai lần chỉ hiện một lần trong dải chọn", () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Cắt ghép sai" }));
    expect(screen.getAllByRole("button", { name: /^Cảnh \d$/ })).toHaveLength(2);
  });

  it("Sai món: gửi món đúng hoặc Không rõ cho từng cảnh, rồi làm lại kịch bản", async () => {
    vi.mocked(api.reportTimeline).mockResolvedValue({ feedback: lesson, job, deleted: false });
    const { onRedoQueued } = open();
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: " Cảnh 1 là canh chua " } });
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 1" }));
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 2" }));
    await screen.findAllByRole("option", { name: "Canh chua cá lóc" });
    fireEvent.change(screen.getByLabelText("Món đúng của cảnh 1"), { target: { value: "Canh chua cá lóc" } });
    fireEvent.change(screen.getByLabelText("Món đúng của cảnh 2"), { target: { value: "__unknown__" } });
    fireEvent.click(send("Gửi và làm lại"));
    await waitFor(() =>
      expect(api.reportTimeline).toHaveBeenCalledWith("tl-2", {
        kind: "wrong_dish",
        reason: "Cảnh 1 là canh chua",
        scenes: [
          { scene_id: "s1", right_dish: "Canh chua cá lóc" },
          { scene_id: "s2", unknown: true },
        ],
        action: "redo",
      })
    );
    expect(onRedoQueued).toHaveBeenCalledWith("concept-2", job);
  });

  it("Ý tưởng không hợp: không có dải cảnh; Chỉ gửi gửi không kèm cảnh", async () => {
    const { onSent } = open();
    fireEvent.click(screen.getByRole("button", { name: "Ý tưởng không hợp" }));
    expect(screen.queryByRole("list", { name: "Chọn cảnh sai" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: "Không hợp quán" } });
    fireEvent.click(send("Chỉ gửi"));
    await waitFor(() =>
      expect(api.reportTimeline).toHaveBeenCalledWith("tl-2", { kind: "bad_idea", reason: "Không hợp quán", scenes: [], action: "none" })
    );
    expect(onSent).toHaveBeenCalled();
  });

  it("Ý tưởng không hợp: không có Gửi và làm lại, chỉ cách tạo ý tưởng mới", () => {
    open();
    expect(send("Gửi và làm lại")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ý tưởng không hợp" }));
    expect(screen.queryByRole("button", { name: "Gửi và làm lại" })).toBeNull();
    expect(screen.getByText("Muốn ý tưởng khác: tạo ý tưởng mới ở bước ①.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Khác" }));
    expect(send("Gửi và làm lại")).toBeInTheDocument();
    expect(screen.queryByText("Muốn ý tưởng khác: tạo ý tưởng mới ở bước ①.")).toBeNull();
  });

  it("mở sẵn với Ý tưởng không hợp (từ câu hỏi ở bước ③): đã chọn, không có Gửi và làm lại", () => {
    const handlers = { onClose: vi.fn(), onRedoQueued: vi.fn(), onDeleted: vi.fn(), onSent: vi.fn() };
    render(<ReportDialog detail={detail()} initialKind="bad_idea" {...handlers} />);
    expect(screen.getByRole("button", { name: "Ý tưởng không hợp" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("button", { name: "Gửi và làm lại" })).toBeNull();
    expect(screen.getByText("Muốn ý tưởng khác: tạo ý tưởng mới ở bước ①.")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Chọn cảnh sai" })).toBeNull();
  });

  it("Sai món: cảnh máy chưa nhận ra món nào thì nói rõ cho tới khi chọn món đúng", async () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 1" }));
    const hint = "Máy chưa nhận ra món nào ở cảnh 2: chọn món đúng thì máy mới học được.";
    expect(screen.queryByText(hint)).toBeNull(); // cảnh 1 đang được coi là Cá kho tộ
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 2" }));
    expect(screen.getByText(hint)).toBeInTheDocument();
    await screen.findAllByRole("option", { name: "Canh chua cá lóc" });
    fireEvent.change(screen.getByLabelText("Món đúng của cảnh 2"), { target: { value: "__unknown__" } });
    expect(screen.getByText(hint)).toBeInTheDocument(); // "Không rõ" vẫn chưa dạy được gì
    fireEvent.change(screen.getByLabelText("Món đúng của cảnh 2"), { target: { value: "Canh chua cá lóc" } });
    expect(screen.queryByText(hint)).toBeNull();
  });

  it("Cắt ghép sai và Khác: nói cảnh được chọn sẽ ít được dùng hơn", () => {
    open();
    const note = "Cảnh bạn chọn sẽ được dùng ít hơn ở các kịch bản sau.";
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    expect(screen.queryByText(note)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cắt ghép sai" }));
    expect(screen.getByText(note)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Khác" }));
    expect(screen.getByText(note)).toBeInTheDocument();
  });

  it("đang có bản làm lại chạy: nói cảnh vừa báo sẽ được tránh ở lần sau, rồi mới mở bản đó", async () => {
    const running = { ...job, status: "running" } as api.JobOut;
    vi.mocked(api.reportTimeline).mockResolvedValue({ feedback: lesson, job: running, deleted: false });
    const { onRedoQueued, onSent } = open();
    fireEvent.click(screen.getByRole("button", { name: "Khác" }));
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: "Chán" } });
    fireEvent.click(send("Gửi và làm lại"));
    expect(await screen.findByText("Đang có bản làm lại chạy; cảnh vừa báo sẽ được tránh ở lần sau.")).toBeInTheDocument();
    expect(onRedoQueued).not.toHaveBeenCalled();
    expect(onSent).not.toHaveBeenCalled();
    expect(send("Gửi và làm lại")).toBeDisabled(); // đã ghi bài học: không gửi lần hai
    fireEvent.click(send("Xem bản đang làm lại"));
    expect(onRedoQueued).toHaveBeenCalledWith("concept-2", running);
  });

  it("xoá kịch bản phải xác nhận; Không xoá thì quay lại", async () => {
    vi.mocked(api.reportTimeline).mockResolvedValue({ feedback: lesson, job: null, deleted: true });
    const { onDeleted } = open();
    fireEvent.click(screen.getByRole("button", { name: "Khác" }));
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: "Trùng kịch bản khác" } });
    fireEvent.click(send("Gửi và xoá kịch bản"));
    expect(api.reportTimeline).not.toHaveBeenCalled();
    expect(screen.getByText("Xoá hẳn kịch bản này? Không lấy lại được. Bài học vẫn được giữ.")).toBeInTheDocument();
    fireEvent.click(send("Không xoá"));
    fireEvent.click(send("Gửi và xoá kịch bản"));
    fireEvent.click(send("Xoá kịch bản"));
    await waitFor(() => expect(api.reportTimeline).toHaveBeenCalledWith("tl-2", expect.objectContaining({ action: "delete" })));
    expect(onDeleted).toHaveBeenCalled();
  });

  it("video đã duyệt: không có nút xoá và nói lý do", () => {
    open(detail({ render_status: "approved", render_id: "r-1" }));
    expect(screen.queryByRole("button", { name: "Gửi và xoá kịch bản" })).toBeNull();
    expect(screen.getByText("Kịch bản đã có video được duyệt nên không xoá được; vẫn báo sai được để hệ thống học.")).toBeInTheDocument();
  });

  it("lỗi máy chủ hiện bằng lời dễ hiểu và mở khoá nút", async () => {
    vi.mocked(api.reportTimeline).mockRejectedValue(Object.assign(new Error("x"), { code: "script_rendering" }));
    open();
    fireEvent.click(screen.getByRole("button", { name: "Khác" }));
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: "Bỏ" } });
    fireEvent.click(send("Chỉ gửi"));
    expect(await screen.findByText("Video của kịch bản này đang được dựng; chờ dựng xong rồi mới xoá.")).toBeInTheDocument();
    expect(send("Chỉ gửi")).toBeEnabled();
  });

  it("Esc hoặc Huỷ thì đóng; không có chữ kỹ thuật", () => {
    const { onClose, container } = open();
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 1" }));
    expectNoBannedWords(container);
    fireEvent.keyDown(screen.getByRole("dialog", { name: "Báo sai" }), { key: "Escape" });
    fireEvent.click(send("Huỷ"));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("tiêu điểm vào hộp khi mở; Enter không gửi form bên ngoài", () => {
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <ReportDialog detail={detail()} onClose={vi.fn()} onRedoQueued={vi.fn()} onDeleted={vi.fn()} onSent={vi.fn()} />
      </form>
    );
    const dialog = screen.getByRole("dialog", { name: "Báo sai" });
    expect(dialog.contains(document.activeElement)).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 1" }));
    // Enter on a select is left alone: browsers never submit a form from a select.
    expect(fireEvent.keyDown(screen.getByLabelText("Món đúng của cảnh 1"), { key: "Enter" })).toBe(true);
    // Enter in the reason box is a new line: allowed, and still does not submit the outer form.
    expect(fireEvent.keyDown(screen.getByLabelText("Lý do (bắt buộc)"), { key: "Enter" })).toBe(true);
    // Buttons keep Enter.
    expect(fireEvent.keyDown(send("Huỷ"), { key: "Enter" })).toBe(true);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("menu không tải được: nói một câu rõ ràng và khoá ô chọn món", async () => {
    vi.mocked(api.getMenuItems).mockRejectedValue(new Error("down"));
    open();
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 1" }));
    expect(await screen.findByText("Chưa tải được menu món. Đóng hộp rồi mở lại.")).toBeInTheDocument();
    expect(screen.getByLabelText("Món đúng của cảnh 1")).toBeDisabled();
  });

  it("đang tải menu thì ô chọn món bị khoá, tải xong thì mở", async () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    fireEvent.click(screen.getByRole("button", { name: "Cảnh 1" }));
    expect(screen.getByLabelText("Món đúng của cảnh 1")).toBeDisabled();
    await screen.findByRole("option", { name: "Canh chua cá lóc" });
    expect(screen.getByLabelText("Món đúng của cảnh 1")).toBeEnabled();
  });

  it("kịch bản không có cảnh để chọn: gợi ý dùng Khác hoặc Ý tưởng không hợp", () => {
    open(detail({ lineage: { timeline_id: "tl-2", clips: [] } }));
    fireEvent.click(screen.getByRole("button", { name: "Sai món" }));
    expect(screen.getByText("Kịch bản này chưa có cảnh để chọn. Hãy chọn “Khác” hoặc “Ý tưởng không hợp”.")).toBeInTheDocument();
  });

  it("làm lại mà máy không nhận việc: nói rõ, không coi như Chỉ gửi", async () => {
    const { onSent, onRedoQueued } = open();
    fireEvent.click(screen.getByRole("button", { name: "Khác" }));
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: "Chán" } });
    fireEvent.click(send("Gửi và làm lại"));
    expect(await screen.findByText("Đã ghi bài học nhưng máy chưa nhận việc viết lại. Đóng hộp rồi bấm Báo sai lại nếu cần.")).toBeInTheDocument();
    expect(onSent).not.toHaveBeenCalled();
    expect(onRedoQueued).not.toHaveBeenCalled();
    // The lesson is already saved: sending again would record it twice.
    expect(send("Gửi và làm lại")).toBeDisabled();
  });

  it("hỏi xoá thì tiêu điểm nhảy vào Không xoá, vẫn nằm trong hộp", () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Khác" }));
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: "Trùng" } });
    fireEvent.click(send("Gửi và xoá kịch bản"));
    expect(send("Không xoá")).toHaveFocus();
    expect(screen.getByRole("dialog", { name: "Báo sai" }).contains(document.activeElement)).toBe(true);
  });

  it("bấm gửi hai lần liền chỉ gọi máy một lần", async () => {
    const { onSent } = open();
    fireEvent.click(screen.getByRole("button", { name: "Khác" }));
    fireEvent.change(screen.getByLabelText("Lý do (bắt buộc)"), { target: { value: "Chán" } });
    const button = send("Chỉ gửi");
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(onSent).toHaveBeenCalled());
    expect(api.reportTimeline).toHaveBeenCalledTimes(1);
  });
});
