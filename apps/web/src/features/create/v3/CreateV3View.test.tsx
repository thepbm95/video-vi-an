import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import CreateV3View from "./CreateV3View";

vi.mock("@/lib/api");

const goTo = (url: string) => window.history.replaceState(null, "", url);
const query = () => Object.fromEntries(new URLSearchParams(window.location.search));

const mkJob = (over: Partial<api.JobOut> = {}): api.JobOut =>
  ({
    id: "job-1",
    kind: "concept_generate",
    status: "queued",
    attempt: 0,
    max_attempts: 3,
    created_at: new Date().toISOString(),
    result: null,
    last_error: null,
    waiting_until: null,
    ...over,
  }) as api.JobOut;
const concept = (over: Partial<api.ConceptOut> & { id: string }): api.ConceptOut =>
  ({
    pillar: "food_craving",
    summary: "Đôi tay cuốn chả\nHook: Mỗi chiếc chả đều cuốn bằng tay\nKể chuyện món.",
    status: "shortlisted",
    format: "story",
    created_at: "2026-12-10T03:00:00Z",
    cover_url: "/api/media/keyframe-x",
    shot_count: 6,
    duration_seconds: 14,
    coverage_ok: true,
    coverage_missing: 0,
    ...over,
  }) as api.ConceptOut;
const storyboard = {
  concept_id: "c1",
  status: "shortlisted",
  pillar: "food_craving",
  format: "story",
  concept_summary: "Đôi tay cuốn chả\nHook: Mỗi chiếc chả đều cuốn bằng tay\nKể chuyện.",
  summary: "Kể chuyện chả lá lốt.",
  shots: [
    { index: 0, role: "food", source: "library", scene_id: "s0", keyframe_url: "/api/media/keyframe-1", content: "Phòng ăn ấm đèn vàng", on_screen_text: null, look: null, effect: null, transition: null, duration_ms: 2000, suggestions: [], warnings: [] },
  ],
  duration_ms: 2000,
  coverage: { ok: true, covered: [], missing: [], unverified_dishes: [], offers: [] },
  approved: false,
  approve_blocked: null,
  review: null,
} as unknown as api.StoryboardOut;
const menu = [{ id: "m1", canonical_name: "Phở Bò Thố Đá", aliases: [], status: "verified" }] as api.MenuItemOut[];

const ideasButton = () => screen.getByRole("button", { name: "Xem ý tưởng trước" });
const writeButton = () => screen.getByRole("button", { name: "Viết luôn" });
const ready = () => waitFor(() => expect(ideasButton()).toBeEnabled());

describe("CreateV3View: màn Tạo video v3", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    goTo("/tao");
    vi.mocked(api.getMenuItems).mockResolvedValue(menu);
    vi.mocked(api.getConcepts).mockResolvedValue([concept({ id: "c1" })]);
    vi.mocked(api.getTimelines).mockResolvedValue({ items: [], total: 0, limit: 200, offset: 0 });
    vi.mocked(api.generateConcepts).mockResolvedValue(mkJob());
    vi.mocked(api.getJobDetail).mockResolvedValue(mkJob({ status: "running" }));
    vi.mocked(api.getSettings).mockResolvedValue(undefined as never);
    vi.mocked(api.getStoryboard).mockResolvedValue(storyboard);
  });
  afterEach(() => goTo("/"));

  it("có thanh trên với 4 mục chính, ô tạo video, danh sách ý tưởng và gợi ý chọn ý ở cột phải", async () => {
    render(<CreateV3View />);
    const nav = screen.getByRole("navigation", { name: "Mục chính" });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual(["Tạo video", "Video của tôi", "Kho clip", "Cài đặt"]);
    expect(within(nav).getByRole("link", { name: "Tạo video" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByRole("button", { name: /Đôi tay cuốn chả/ })).toBeInTheDocument();
    expect(screen.getByText("Chọn một ý tưởng")).toBeInTheDocument();
    await ready();
  });

  it("Xem ý tưởng trước gửi auto_script false, ghi job và chế độ vào đường dẫn, hiện màn chờ", async () => {
    render(<CreateV3View />);
    await ready();
    fireEvent.click(ideasButton());
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ auto_script: false }));
    await waitFor(() => expect(query()).toEqual({ job: "job-1", mode: "ideas" }));
    expect(await screen.findByText("AI đang lên ý tưởng…")).toBeInTheDocument();
  });

  it("Viết luôn gửi auto_script true; màn chờ nói AI đang viết kịch bản và có Mở màn biên tập khi xong", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValueOnce(mkJob({ status: "running" }));
    render(<CreateV3View openEditor={vi.fn()} />);
    await ready();
    fireEvent.click(writeButton());
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ auto_script: true }));
    await waitFor(() => expect(query()).toEqual({ job: "job-1", mode: "write" }));
    expect(await screen.findByText("AI đang viết kịch bản…")).toBeInTheDocument();
  });

  it("Viết luôn xong có kịch bản: tự mở màn biên tập đúng mã", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(mkJob({ status: "succeeded", result: { timeline_id: "tl-7" } }));
    const openEditor = vi.fn();
    goTo("/tao?job=job-1&mode=write");
    render(<CreateV3View openEditor={openEditor} />);
    await waitFor(() => expect(openEditor).toHaveBeenCalledWith("tl-7"));
    expect(openEditor).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("link", { name: "Mở màn biên tập" })).toHaveAttribute("href", "/edit?timeline=tl-7");
  });

  it("U-state: huy hiệu thiếu cảnh ở danh sách đọc cùng nguồn với bảng phải và tải lại khi bảng đủ cảnh", async () => {
    vi.mocked(api.getConcepts).mockResolvedValueOnce([concept({ id: "c1", coverage_ok: false, coverage_missing: 2 })]);
    vi.mocked(api.getConcepts).mockResolvedValue([concept({ id: "c1", coverage_ok: true, coverage_missing: 0 })]);
    goTo("/tao?concept=c1");
    render(<CreateV3View />);
    // Bảng phải báo đủ cảnh; thẻ bên trái không được giữ "Thiếu 2 cảnh" cũ.
    const card = await screen.findByRole("button", { name: /Đôi tay cuốn chả/ });
    await waitFor(() => expect(card).toHaveTextContent("Đủ cảnh"));
    expect(card).not.toHaveTextContent(/Thiếu/);
    await waitFor(() => expect(api.getConcepts).toHaveBeenCalledTimes(2));
  });

  it("U-state: bảng phải còn thiếu thì thẻ trái nói đúng số thiếu của bảng phải, dù danh sách cũ ghi khác", async () => {
    vi.mocked(api.getConcepts).mockResolvedValue([concept({ id: "c1", coverage_ok: true, coverage_missing: 0 })]);
    vi.mocked(api.getStoryboard).mockResolvedValue({
      ...storyboard,
      coverage: { ok: false, covered: [], missing: [{ shot_index: 1, description: "a" }, { shot_index: 2, description: "b" }, { shot_index: 3, description: "c" }], unverified_dishes: [], offers: [] },
    } as unknown as api.StoryboardOut);
    goTo("/tao?concept=c1");
    render(<CreateV3View />);
    const card = await screen.findByRole("button", { name: /Đôi tay cuốn chả/ });
    await waitFor(() => expect(card).toHaveTextContent("Thiếu 3 cảnh"));
  });

  it("Xem ý tưởng xong: bỏ job khỏi đường dẫn, mở ý tưởng mới lập và tải lại danh sách", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(mkJob({ status: "succeeded", result: { concept_ids: ["c1"], idea_concept_id: "c1" } }));
    goTo("/tao?job=job-1&mode=ideas");
    render(<CreateV3View />);
    await waitFor(() => expect(query()).toEqual({ concept: "c1" }));
    expect(api.getConcepts).toHaveBeenCalledTimes(2);
    expect(await screen.findByRole("heading", { name: "Đôi tay cuốn chả" })).toBeInTheDocument();
    expect(await screen.findByRole("list", { name: "Các cảnh của ý tưởng" })).toBeInTheDocument();
  });

  it("Viết luôn xong nhưng chưa có kịch bản (ý cần duyệt): dừng ở ý tưởng và nói rõ vì sao", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(
      mkJob({ status: "succeeded", result: { concept_ids: ["c1"], idea_concept_id: "c1", coverage_ok: true, storyboard_created: true } })
    );
    const openEditor = vi.fn();
    goTo("/tao?job=job-1&mode=write");
    render(<CreateV3View openEditor={openEditor} />);
    expect(await screen.findByText(/cần bạn duyệt bảng phân cảnh/)).toBeInTheDocument();
    expect(query()).toEqual({ concept: "c1" });
    expect(openEditor).not.toHaveBeenCalled();
  });

  it("Viết luôn dừng vì kho thiếu cảnh: nói rõ kho chưa đủ cảnh, mở ý tưởng đó, không mở màn biên tập", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(
      mkJob({ status: "succeeded", result: { concept_ids: ["c1"], storyboard_concept_id: "c1", coverage_ok: false, missing_shots: 2 } })
    );
    const openEditor = vi.fn();
    goTo("/tao?job=job-1&mode=write");
    render(<CreateV3View openEditor={openEditor} />);
    expect(await screen.findByText(/Kho clip chưa đủ cảnh cho ý tưởng này nên chưa viết kịch bản/)).toBeInTheDocument();
    expect(query()).toEqual({ concept: "c1" });
    expect(openEditor).not.toHaveBeenCalled();
  });

  it("bấm một ý tưởng thì mở nó ở cột phải và ghi vào đường dẫn", async () => {
    render(<CreateV3View />);
    fireEvent.click(await screen.findByRole("button", { name: /Đôi tay cuốn chả/ }));
    expect(query()).toEqual({ concept: "c1" });
    expect(await screen.findByRole("heading", { name: "Đôi tay cuốn chả" })).toBeInTheDocument();
  });

  it("duyệt xong (OK, chuyển sang biên tập): theo dõi việc viết kịch bản, ý tưởng vẫn nằm trong đường dẫn", async () => {
    vi.mocked(api.approveStoryboard).mockResolvedValue(mkJob({ id: "job-s" }));
    goTo("/tao?concept=c1");
    render(<CreateV3View />);
    fireEvent.click(await screen.findByRole("button", { name: "OK, chuyển sang biên tập" }));
    await waitFor(() => expect(query()).toEqual({ job: "job-s", mode: "write", concept: "c1" }));
    expect(await screen.findByText("AI đang viết kịch bản…")).toBeInTheDocument();
  });

  it("Gửi AI chỉnh ý tưởng: màn chờ nói AI đang chỉnh; xong thì mở lại bảng của chính ý tưởng đó", async () => {
    vi.mocked(api.putStoryboardReview).mockResolvedValue(storyboard);
    vi.mocked(api.reviseStoryboard).mockResolvedValue(mkJob({ id: "job-r" }));
    vi.mocked(api.getJobDetail).mockResolvedValue(mkJob({ id: "job-r", status: "succeeded", result: { storyboard_concept_id: "c1", concept_ids: ["c1"] } }));
    goTo("/tao?concept=c1");
    render(<CreateV3View />);
    fireEvent.change(await screen.findByLabelText("Góp ý cả ý tưởng"), { target: { value: "thêm cảnh lửa" } });
    fireEvent.click(screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" }));
    await waitFor(() => expect(api.reviseStoryboard).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(query()).toEqual({ concept: "c1" }));
    expect(await screen.findByRole("list", { name: "Các cảnh của ý tưởng" })).toBeInTheDocument();
  });

  it("Gửi AI chỉnh ý tưởng đang chạy: màn chờ ghi AI đang chỉnh ý tưởng và thẻ ý tưởng ghi AI đang chỉnh", async () => {
    goTo("/tao?job=job-r&mode=revise&concept=c1");
    render(<CreateV3View />);
    expect(await screen.findByText("AI đang chỉnh ý tưởng…")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Đôi tay cuốn chả/ })).toHaveTextContent("AI đang chỉnh");
  });

  it("Sửa ý tưởng khi chưa có bảng: gọi sửa ý tưởng, theo dõi việc đó; xong thì mở lại chính ý tưởng và báo đã chỉnh", async () => {
    vi.mocked(api.getConcepts).mockResolvedValue([concept({ id: "c1", status: "proposed" })]);
    vi.mocked(api.getStoryboard).mockRejectedValue(Object.assign(new Error("Không tìm thấy bảng phân cảnh."), { status: 404 }));
    vi.mocked(api.getCoverage).mockResolvedValue({ concept_id: "c1", status: "proposed", has_storyboard: false, coverage: { ok: true, covered: [], missing: [], unverified_dishes: [], offers: [] } } as unknown as api.CoverageStateOut);
    vi.mocked(api.reviseIdea).mockResolvedValue(mkJob({ id: "job-i" }));
    vi.mocked(api.getJobDetail).mockResolvedValue(
      mkJob({ id: "job-i", status: "succeeded", result: { idea_concept_id: "c1", idea_revised: true, coverage_ok: true, storyboard_created: false } })
    );
    goTo("/tao?concept=c1");
    render(<CreateV3View />);
    fireEvent.change(await screen.findByLabelText("Góp ý cả ý tưởng"), { target: { value: "Bỏ cảnh khách cắn chả" } });
    fireEvent.click(screen.getByRole("button", { name: "Gửi AI chỉnh ý tưởng" }));
    await waitFor(() => expect(api.reviseIdea).toHaveBeenCalledWith("c1", "Bỏ cảnh khách cắn chả"));
    expect(api.generateConcepts).not.toHaveBeenCalled();
    await waitFor(() => expect(query()).toEqual({ concept: "c1" }));
    expect(await screen.findByText("AI đã chỉnh lại ý tưởng theo góp ý của bạn.")).toBeInTheDocument();
  });

  it("Sửa ý tưởng đang chạy: màn chờ ghi AI đang chỉnh lại ý tưởng (giữ ý cũ) và thẻ ý tưởng ghi AI đang chỉnh", async () => {
    goTo("/tao?job=job-i&mode=reviseIdea&concept=c1");
    render(<CreateV3View />);
    expect(await screen.findByText("AI đang chỉnh lại ý tưởng…")).toBeInTheDocument();
    expect(screen.getByText(/giữ nguyên ý tưởng này/)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Đôi tay cuốn chả/ })).toHaveTextContent("AI đang chỉnh");
  });

  it("Sửa ý tưởng xong nhưng kho vẫn thiếu cảnh: báo đã chỉnh và còn thiếu cảnh", async () => {
    vi.mocked(api.getJobDetail).mockResolvedValue(
      mkJob({ id: "job-i", status: "succeeded", result: { idea_concept_id: "c1", idea_revised: true, coverage_ok: false, missing_shots: [2] } })
    );
    goTo("/tao?job=job-i&mode=reviseIdea&concept=c1");
    render(<CreateV3View />);
    await waitFor(() => expect(query()).toEqual({ concept: "c1" }));
    expect(await screen.findByText(/AI đã chỉnh lại ý tưởng.*còn thiếu/)).toBeInTheDocument();
  });

  it("Thôi, xem ý tưởng trước: thôi chờ việc, bỏ job khỏi đường dẫn (không gửi việc mới)", async () => {
    goTo("/tao?job=job-1&mode=write");
    render(<CreateV3View />);
    fireEvent.click(await screen.findByRole("button", { name: "Thôi, xem ý tưởng trước" }));
    await waitFor(() => expect(query()).toEqual({}));
    expect(screen.getByText("Chọn một ý tưởng")).toBeInTheDocument();
    expect(api.generateConcepts).not.toHaveBeenCalled();
  });

  it("Lên ý tưởng khác gửi lại như Xem ý tưởng trước (cùng ô ý tưởng)", async () => {
    render(<CreateV3View />);
    await ready();
    fireEvent.change(screen.getByLabelText("Ý tưởng của bạn"), { target: { value: "Bữa tối gia đình" } });
    fireEvent.click(screen.getByRole("button", { name: "Lên ý tưởng khác" }));
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ auto_script: false, user_idea: "Bữa tối gia đình" }));
  });

  it("thiếu thực đơn: Lên ý tưởng khác cũng khoá", async () => {
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    render(<CreateV3View />);
    await screen.findByRole("alert");
    expect(screen.getByRole("button", { name: "Lên ý tưởng khác" })).toBeDisabled();
  });

  it("danh sách ý tưởng lỗi: báo bằng tiếng Việt, ô tạo video vẫn dùng được", async () => {
    vi.mocked(api.getConcepts).mockRejectedValue(new Error("network"));
    render(<CreateV3View />);
    expect(await screen.findByText("Không tải được danh sách ý tưởng.")).toBeInTheDocument();
    await ready();
  });

  it("không có chữ cấm hay mã kỹ thuật (mở sẵn '?' và Nâng cao)", async () => {
    const { container } = render(<CreateV3View />);
    await screen.findByRole("button", { name: /Đôi tay cuốn chả/ });
    await ready();
    fireEvent.click(screen.getByRole("button", { name: "Giải thích phần tạo video" }));
    fireEvent.click(screen.getByRole("button", { name: /Nâng cao/ }));
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
    await act(async () => undefined);
  });
});
