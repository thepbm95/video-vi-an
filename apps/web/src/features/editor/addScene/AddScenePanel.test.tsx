import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import { FIXTURE_IDS, keyframeUrl, makeEditorTimeline } from "../editorFixtures";
import AddScenePanel from "./AddScenePanel";
import type { FlowJob, FlowOptions, TimelineEditOut } from "./addSceneApi";
import { ANIM_POLL_MAX, ANIM_POLL_MS, FLOW_POLL_MAX, FLOW_POLL_MS } from "./addSceneModel";

const api = vi.hoisted(() => ({
  searchLibrary: vi.fn(),
  insertScene: vi.fn(),
  getFlowOptions: vi.fn(),
  getTimelineFlowJobs: vi.fn(),
  getTimeline: vi.fn(),
  createTimelineFlowJob: vi.fn(),
  cancelFlowJob: vi.fn(),
  importFlowClip: vi.fn(),
  getAnimatedOptions: vi.fn(),
  createAnimatedScene: vi.fn(),
  getAnimatedJob: vi.fn(),
  getAnimatedSource: vi.fn(),
  excludeAnimatedScene: vi.fn(),
  restoreAnimatedScene: vi.fn(),
  insertScenes: vi.fn(),
}));
vi.mock("./addSceneApi", () => api);

const detail = makeEditorTimeline();
const NEW_SCENE = "00000000-0000-4000-8000-000000000999";
const hit = (sceneId: string, extra: Record<string, unknown> = {}) => ({
  scene_id: sceneId,
  source_id: "00000000-0000-4000-8000-000000000500",
  start_ms: 0,
  end_ms: 3200,
  keyframe_urls: [keyframeUrl(sceneId, 1), keyframeUrl(sceneId, 2)],
  lexical: 0.5,
  quality: 0.8,
  recent_uses: 0,
  score: 0.9,
  similarity: 0.9,
  transcript: null,
  ...extra,
});

const OPTIONS: FlowOptions = {
  balance: "Thiếu ở nguồn",
  cost_credits: 10,
  cost_label: "10 lượt mỗi lần tạo",
  owner_steps: [],
  warnings: [],
  situations: [
    { key: "dao_chao", label: "Đảo chảo", seconds: 6, use_when: "Khung đầu và khung cuối đều có món đang được đảo trong chảo.", risk: "AI hay làm nguyên liệu bay mất." },
    { key: "hoi_nong", label: "Hơi nóng bốc lên", seconds: 5, use_when: "Cần nhấn mạnh hơi nóng.", risk: "Hơi quá đậm." },
  ],
};
const JOB_ID = "00000000-0000-4000-8000-000000000777";
const job = (overrides: Partial<FlowJob> = {}): FlowJob => ({
  id: JOB_ID,
  concept_id: FIXTURE_IDS.concept,
  aspect_ratio: "9:16",
  balance: "Thiếu ở nguồn",
  cost_confirmed: true,
  cost_credits: 10,
  cost_label: "10 lượt mỗi lần tạo",
  created_at: "2026-12-10T09:00:00Z",
  created_by: "Người thử",
  dish: null,
  end: { scene_id: FIXTURE_IDS.scenes[2], keyframe: 2 },
  start: { scene_id: FIXTURE_IDS.scenes[1], keyframe: 2 },
  folder: "flow-jobs/goi-1",
  insert_at: 2,
  timeline_id: FIXTURE_IDS.timeline,
  model: "Veo 3.1 - Lite",
  owner_steps: ["Mở Google Flow trong Chrome của bạn.", "Tải bản 720p về và tự lưu vào máy."],
  warnings: ['Video có chữ nhỏ mờ "Veo" ở góc dưới bên phải.'],
  prompt: "prompt",
  prompt_seconds: 6,
  shot_description: "Cảnh AI chèn vào vị trí 3 của video, giữa hai cảnh đã có",
  shot_index: 2,
  situation: "dao_chao",
  situation_label: "Đảo chảo",
  status: "waiting_owner",
  ...overrides,
});

const answer = (): TimelineEditOut => ({ timeline: makeEditorTimeline(), fixes: [], events: 1, claim_changes: [], event_ids: [], invalidated_renders: [] }) as unknown as TimelineEditOut;

const onClose = vi.fn();
const onInserted = vi.fn();
const open = (index = 2, clips = detail.lineage.clips) =>
  render(
    <AddScenePanel
      title="Thêm cảnh vào giữa cảnh 2 và 3"
      timelineId={detail.id}
      clips={clips}
      index={index}
      onClose={onClose}
      onInserted={onInserted}
    />
  );
const tab = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  onClose.mockReset();
  onInserted.mockReset();
  api.getFlowOptions.mockResolvedValue(OPTIONS);
  api.getTimelineFlowJobs.mockResolvedValue([]);
  api.getAnimatedOptions.mockResolvedValue(ANIM_OPTIONS);
});

describe("Panel Thêm cảnh: khung và ba tab", () => {
  it("có tiêu đề, nút đóng, ba tab (Kho mở sẵn) và chưa gọi API nào", () => {
    open();
    expect(screen.getByRole("heading", { level: 2, name: "Thêm cảnh vào giữa cảnh 2 và 3" })).toBeInTheDocument();
    const tabs = screen.getByRole("group", { name: "Nguồn của cảnh mới" });
    expect(within(tabs).getAllByRole("button").map((b) => b.textContent)).toEqual(["Kho", "Hoạt hoạ", "Cảnh AI Flow"]);
    expect(screen.getByRole("button", { name: "Kho" })).toHaveAttribute("aria-pressed", "true");
    for (const fn of Object.values(api)) expect(fn).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Đóng chỗ thêm cảnh" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("nút ? mở lời giải thích", () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Giải thích thêm cảnh" }));
    expect(screen.getByRole("note")).toHaveTextContent(/Kho/);
  });
});

describe("Tab Kho", () => {
  it("tìm theo mô tả (searchScenes) và hiện lưới ảnh; ô trống thì không tìm", async () => {
    api.searchLibrary.mockResolvedValue([hit(NEW_SCENE), hit("00000000-0000-4000-8000-000000000998")]);
    open();
    expect(screen.getByRole("button", { name: "Tìm cảnh" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Tìm cảnh trong Kho"), { target: { value: "hơi nóng" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm cảnh" }));
    expect(api.searchLibrary).toHaveBeenCalledWith("hơi nóng");
    const grid = await screen.findByRole("list", { name: "Kết quả tìm trong Kho" });
    expect(within(grid).getAllByRole("button")).toHaveLength(2);
    expect(within(grid).getAllByRole("button")[0]).toHaveAccessibleName("Cảnh 1 trong kết quả, 3,2 giây");
    // 2 ảnh khung: máy chủ lấy ảnh thứ (2 + 1) // 2 = 1.
    expect(grid.querySelector("img")).toHaveAttribute("src", keyframeUrl(NEW_SCENE, 1));
  });

  it("cảnh đã có trong video bị khoá, kèm chữ nói rõ", async () => {
    api.searchLibrary.mockResolvedValue([hit(FIXTURE_IDS.scenes[0]), hit(NEW_SCENE)]);
    open();
    fireEvent.change(screen.getByLabelText("Tìm cảnh trong Kho"), { target: { value: "món" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm cảnh" }));
    const used = await screen.findByRole("button", { name: /đã có trong video/ });
    expect(used).toBeDisabled();
    expect(used).toHaveTextContent("Đã có trong video");
  });

  it("không có kết quả thì nói rõ, không bịa cảnh", async () => {
    api.searchLibrary.mockResolvedValue([]);
    open();
    fireEvent.change(screen.getByLabelText("Tìm cảnh trong Kho"), { target: { value: "xyz" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm cảnh" }));
    expect(await screen.findByText(/Không thấy cảnh nào khớp/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Thêm cảnh này" })).not.toBeInTheDocument();
  });

  it("chọn một thẻ rồi Thêm: chèn đúng cảnh ở đúng vị trí, không gửi tên món, báo lên trên", async () => {
    api.searchLibrary.mockResolvedValue([hit(NEW_SCENE)]);
    const out = answer();
    api.insertScene.mockResolvedValue(out);
    open(2);
    fireEvent.change(screen.getByLabelText("Tìm cảnh trong Kho"), { target: { value: "nồi" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm cảnh" }));
    const add = await screen.findByRole("button", { name: "Thêm cảnh này" });
    expect(add).toBeDisabled();
    fireEvent.click(await screen.findByRole("button", { name: /^Cảnh 1 trong kết quả/ }));
    expect(add).toBeEnabled();
    fireEvent.click(add);
    await waitFor(() => expect(onInserted).toHaveBeenCalledWith(out, NEW_SCENE, 2));
    expect(api.insertScene).toHaveBeenCalledTimes(1);
    expect(api.insertScene).toHaveBeenCalledWith(detail.id, NEW_SCENE, 2);
  });

  it("máy chủ từ chối thì hiện câu tiếng Việt và không báo đã chèn", async () => {
    api.searchLibrary.mockResolvedValue([hit(NEW_SCENE)]);
    api.insertScene.mockRejectedValue(new ApiError(409, "Cảnh này đã có trong video.", "scene_already_used", "scene_already_used"));
    open();
    fireEvent.change(screen.getByLabelText("Tìm cảnh trong Kho"), { target: { value: "nồi" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm cảnh" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Cảnh 1 trong kết quả/ }));
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh này" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Cảnh này đã có trong video.");
    expect(onInserted).not.toHaveBeenCalled();
  });
});

describe("Tab Kho: chọn món khi cảnh có món đã xác minh", () => {
  const search = async (hits: ReturnType<typeof hit>[]) => {
    api.searchLibrary.mockResolvedValue(hits);
    fireEvent.change(screen.getByLabelText("Tìm cảnh trong Kho"), { target: { value: "món" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm cảnh" }));
    await screen.findByRole("list", { name: "Kết quả tìm trong Kho" });
  };

  it("cảnh có verified_dishes: hiện ô chọn món với đúng danh sách đó, chọn một món thì gửi dish_name", async () => {
    api.insertScene.mockResolvedValue(answer());
    open(2);
    await search([hit(NEW_SCENE, { verified_dishes: ["Chả cá lăng", "Bún đậu"] })]);
    expect(screen.queryByLabelText("Món trong cảnh này")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Cảnh 1 trong kết quả/ }));
    const select = screen.getByLabelText("Món trong cảnh này");
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Chả cá lăng", "Bún đậu", "Không ghi tên món"]);
    fireEvent.change(select, { target: { value: "Bún đậu" } });
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh này" }));
    await waitFor(() => expect(api.insertScene).toHaveBeenCalledWith(detail.id, NEW_SCENE, 2, "Bún đậu"));
  });

  it("để mặc định thì gửi món đầu của danh sách", async () => {
    api.insertScene.mockResolvedValue(answer());
    open(2);
    await search([hit(NEW_SCENE, { verified_dishes: ["Chả cá lăng"] })]);
    fireEvent.click(screen.getByRole("button", { name: /^Cảnh 1 trong kết quả/ }));
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh này" }));
    await waitFor(() => expect(api.insertScene).toHaveBeenCalledWith(detail.id, NEW_SCENE, 2, "Chả cá lăng"));
  });

  it("chọn Không ghi tên món thì không gửi dish_name", async () => {
    api.insertScene.mockResolvedValue(answer());
    open(2);
    await search([hit(NEW_SCENE, { verified_dishes: ["Chả cá lăng"] })]);
    fireEvent.click(screen.getByRole("button", { name: /^Cảnh 1 trong kết quả/ }));
    fireEvent.change(screen.getByLabelText("Món trong cảnh này"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh này" }));
    await waitFor(() => expect(api.insertScene).toHaveBeenCalledWith(detail.id, NEW_SCENE, 2));
    expect(api.insertScene.mock.calls[0]).toHaveLength(3);
  });

  it("cảnh không có món đã xác minh: không hỏi món, không gửi dish_name", async () => {
    api.insertScene.mockResolvedValue(answer());
    open(2);
    await search([hit(NEW_SCENE, { verified_dishes: [] })]);
    fireEvent.click(screen.getByRole("button", { name: /^Cảnh 1 trong kết quả/ }));
    expect(screen.queryByLabelText("Món trong cảnh này")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh này" }));
    await waitFor(() => expect(api.insertScene).toHaveBeenCalledTimes(1));
    expect(api.insertScene.mock.calls[0]).toEqual([detail.id, NEW_SCENE, 2]);
  });

  it("đổi sang cảnh khác thì ô món theo danh sách của cảnh đó", async () => {
    open(2);
    const other = "00000000-0000-4000-8000-000000000998";
    await search([hit(NEW_SCENE, { verified_dishes: ["Chả cá lăng"] }), hit(other, { verified_dishes: ["Bún đậu"] })]);
    fireEvent.click(screen.getByRole("button", { name: /^Cảnh 1 trong kết quả/ }));
    expect(screen.getByLabelText("Món trong cảnh này")).toHaveValue("Chả cá lăng");
    fireEvent.click(screen.getByRole("button", { name: /^Cảnh 2 trong kết quả/ }));
    expect(screen.getByLabelText("Món trong cảnh này")).toHaveValue("Bún đậu");
  });
});

const ANIM_SOURCE = "00000000-0000-4000-8000-000000000a01";
const ANIM_JOB = "00000000-0000-4000-8000-000000000a02";
const ANIM_SCENE = "00000000-0000-4000-8000-000000000a03";
const animTemplate = (id: string, label: string, extra: Record<string, unknown> = {}) => ({
  id,
  label,
  note: "",
  needs_dish: false,
  available: true,
  reason: null,
  dishes: [],
  ...extra,
});
const ANIM_OPTIONS = {
  enabled: true,
  disabled_reason: null,
  label: "Cảnh hoạt hoạ do máy dựng",
  seconds: [2, 3, 5],
  templates: [
    animTemplate("dish_title", "Thẻ tên món", { needs_dish: true, dishes: ["Chả cá lăng", "Bún đậu"], note: "Tên món lấy từ thực đơn đã duyệt." }),
    animTemplate("logo3d", "Logo 3D"),
    animTemplate("dish_carousel", "Ảnh món bay 3D", { available: false, reason: "Thiếu ở nguồn: cần ít nhất 2 cảnh thật đã xác nhận món." }),
    animTemplate("price_card", "Thẻ giá", { needs_dish: true, dishes: ["Gỏi cuốn tôm thịt"] }),
    animTemplate("place_card", "Thẻ địa chỉ quán", { available: false, reason: "Thiếu ở nguồn: chưa có địa chỉ quán trong Cài đặt." }),
    animTemplate("intro_card", "Thẻ mở đầu"),
  ],
};
const animJob = (status: string, result: Record<string, unknown> | null = null, extra: Record<string, unknown> = {}) => ({
  id: ANIM_JOB,
  kind: "source_import",
  status,
  attempt: 1,
  max_attempts: 3,
  created_at: "2026-12-10T09:00:00Z",
  result,
  ...extra,
});
const animSource = (status: string, scenes: { id: string; blocked?: boolean }[] = []) => ({
  id: ANIM_SOURCE,
  import_status: status,
  scene_count: scenes.length,
  scenes: scenes.map((scene) => ({ blocked: false, start_ms: 0, end_ms: 3000, keyframe_urls: [], ...scene })),
});

describe("Tab Hoạt hoạ (J4): mẫu do máy chủ trả, tạo, theo dõi job, chèn vào khe", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    api.getAnimatedOptions.mockResolvedValue(ANIM_OPTIONS);
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const flush = async (ms = 0) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  };
  const openAnim = async (index = 2) => {
    open(index);
    tab("Hoạt hoạ");
    await flush();
  };
  const templateButton = (name: RegExp | string) => within(screen.getByRole("group", { name: "Mẫu hoạt hoạ" })).getByRole("button", { name });

  it("chưa mở tab thì không gọi API; mở thì đọc mẫu của máy chủ: đúng nhãn máy chủ, không còn 6 mẫu thiết kế cũ", async () => {
    open();
    expect(api.getAnimatedOptions).not.toHaveBeenCalled();
    tab("Hoạt hoạ");
    await flush();
    expect(api.getAnimatedOptions).toHaveBeenCalledTimes(1);
    const group = screen.getByRole("group", { name: "Mẫu hoạt hoạ" });
    expect(within(group).getAllByRole("button").map((b) => b.querySelector("span")?.textContent)).toEqual([
      "Thẻ tên món",
      "Logo 3D",
      "Ảnh món bay 3D",
      "Thẻ giá",
      "Thẻ địa chỉ quán",
      "Thẻ mở đầu",
    ]);
    for (const old of ["Đếm số Top 3", "Danh sách món", "Chữ lớn giới thiệu"]) expect(screen.queryByText(old)).not.toBeInTheDocument();
    const lengths = screen.getByRole("group", { name: "Độ dài cảnh hoạt hoạ" });
    expect(within(lengths).getAllByRole("button").map((b) => b.textContent)).toEqual(["2 giây", "3 giây", "5 giây"]);
    expect(within(lengths).getByRole("button", { name: "3 giây" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Cảnh minh hoạ do studio tự dựng (miễn phí), không thay cho cảnh quay thật của món.")).toBeInTheDocument();
    expect(screen.getByText("Độ dài")).toBeInTheDocument();
    // mỗi ô mẫu có khung minh hoạ
    expect(within(group).getAllByTestId("template-art")).toHaveLength(6);
  });

  it("mẫu thiếu dữ liệu hiện xám, khoá, kèm lý do của máy chủ viết lại cho chủ quán (không lộ cụm 'Thiếu ở nguồn')", async () => {
    await openAnim();
    const ship = templateButton(/Ảnh món bay 3D/);
    expect(ship).toBeDisabled();
    expect(ship).toHaveTextContent("Cần ít nhất 2 cảnh thật đã xác nhận đúng món và không dính chữ");
    expect(ship).not.toHaveTextContent("Thiếu ở nguồn");
    expect(templateButton(/Thẻ địa chỉ quán/)).toBeDisabled();
    expect(templateButton(/Thẻ địa chỉ quán/)).toHaveTextContent("Chưa nhập địa chỉ quán trong Cài đặt");
    expect(templateButton(/Logo 3D/)).toBeEnabled();
  });

  it("mẫu cần món: chưa chọn món thì nút khoá; chọn món trong danh sách của máy chủ rồi mới tạo", async () => {
    await openAnim();
    const add = screen.getByRole("button", { name: "Thêm (miễn phí)" });
    expect(add).toBeDisabled();
    expect(screen.getByText("Chọn món để tiếp tục.")).toBeInTheDocument();
    const select = screen.getByLabelText("Món của cảnh");
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Chọn món", "Chả cá lăng", "Bún đậu"]);
    fireEvent.change(select, { target: { value: "Bún đậu" } });
    expect(add).toBeEnabled();
    fireEvent.click(templateButton(/Logo 3D/));
    expect(screen.queryByLabelText("Món của cảnh")).not.toBeInTheDocument();
    expect(add).toBeEnabled();
  });

  it("tạo -> chờ job -> chờ phân tích clip -> chèn cảnh vào khe đang chọn, không gửi tên món, báo lên trên đúng một lần", async () => {
    api.createAnimatedScene.mockResolvedValue(animJob("queued"));
    api.getAnimatedJob.mockResolvedValueOnce(animJob("running")).mockResolvedValue(animJob("succeeded", { source_id: ANIM_SOURCE }));
    api.getAnimatedSource
      .mockResolvedValueOnce(animSource("downloaded"))
      .mockResolvedValueOnce(animSource("analyzing"))
      .mockResolvedValue(animSource("indexed", [{ id: ANIM_SCENE }]));
    api.insertScenes.mockResolvedValue(answer());
    await openAnim(3);
    fireEvent.change(screen.getByLabelText("Món của cảnh"), { target: { value: "Chả cá lăng" } });
    fireEvent.click(screen.getByRole("button", { name: "5 giây" }));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush();
    expect(api.createAnimatedScene).toHaveBeenCalledWith({ template: "dish_title", seconds: 5, dish: "Chả cá lăng" });
    // Đang dựng: chữ trên nút đổi thành "Đang dựng cảnh…" kèm vòng xoay (U-polish mục 12)
    expect(screen.getByRole("button", { name: "Đang dựng cảnh…" })).toBeDisabled();
    expect(screen.getByTestId("anim-spinner")).toBeInTheDocument();
    await flush(ANIM_POLL_MS * 2);
    expect(api.getAnimatedJob).toHaveBeenCalledWith(ANIM_JOB);
    expect(screen.getByText("Đang nhập cảnh vào Kho…")).toBeInTheDocument();
    expect(api.insertScenes).not.toHaveBeenCalled();
    await flush(ANIM_POLL_MS * 3);
    expect(api.getAnimatedSource).toHaveBeenCalledWith(ANIM_SOURCE);
    expect(api.insertScenes).toHaveBeenCalledTimes(1);
    expect(api.insertScenes).toHaveBeenCalledWith(detail.id, [ANIM_SCENE], 3);
    expect(onInserted).toHaveBeenCalledTimes(1);
    expect(onInserted).toHaveBeenCalledWith(expect.anything(), ANIM_SCENE, 3);
  });

  it("mẫu không cần món: gửi đúng mẫu và độ dài, không có món; cảnh đã có trong video thì không chèn lại", async () => {
    api.createAnimatedScene.mockResolvedValue(animJob("succeeded", { source_id: ANIM_SOURCE }));
    api.getAnimatedSource.mockResolvedValue(animSource("eligible", [{ id: FIXTURE_IDS.scenes[0] }, { id: ANIM_SCENE }, { id: "00000000-0000-4000-8000-000000000a04", blocked: true }]));
    api.insertScenes.mockResolvedValue(answer());
    await openAnim(1);
    fireEvent.click(templateButton(/Thẻ mở đầu/));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush();
    expect(api.createAnimatedScene).toHaveBeenCalledWith({ template: "intro_card", seconds: 3 });
    expect(api.insertScenes).toHaveBeenCalledWith(detail.id, [ANIM_SCENE], 1);
  });

  it("job lỗi: hiện câu lỗi tiếng Việt (qua lọc), không chèn, nút bấm lại được", async () => {
    api.createAnimatedScene.mockResolvedValue(animJob("queued"));
    api.getAnimatedJob.mockResolvedValue(animJob("failed", null, { last_error: "Dựng cảnh quá giờ" }));
    await openAnim();
    fireEvent.click(templateButton(/Logo 3D/));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush(ANIM_POLL_MS);
    expect(screen.getByRole("alert")).toHaveTextContent("Dựng cảnh quá giờ");
    expect(api.insertScenes).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Thêm (miễn phí)" })).toBeEnabled();
  });

  it("clip nhập xong nhưng bị chặn: báo Kho chưa nhập được, không chèn", async () => {
    api.createAnimatedScene.mockResolvedValue(animJob("succeeded", { source_id: ANIM_SOURCE }));
    api.getAnimatedSource.mockResolvedValue(animSource("failed"));
    await openAnim();
    fireEvent.click(templateButton(/Logo 3D/));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush();
    expect(screen.getByRole("alert")).toHaveTextContent("Kho chưa nhập được");
    expect(api.insertScenes).not.toHaveBeenCalled();
  });

  it("quá thời gian chờ: thôi đọc, nói cảnh (nếu xong) nằm trong Kho", async () => {
    api.createAnimatedScene.mockResolvedValue(animJob("queued"));
    api.getAnimatedJob.mockResolvedValue(animJob("running"));
    await openAnim();
    fireEvent.click(templateButton(/Logo 3D/));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush(ANIM_POLL_MS * (ANIM_POLL_MAX + 3));
    expect(screen.getByRole("alert")).toHaveTextContent("nằm trong Kho");
    const calls = api.getAnimatedJob.mock.calls.length;
    await flush(ANIM_POLL_MS * 5);
    expect(api.getAnimatedJob.mock.calls.length).toBe(calls);
  });

  it("chèn lỗi: cảnh đã vào Kho nhưng chưa chèn được, kèm hướng dẫn tab Kho; không báo lên trên", async () => {
    api.createAnimatedScene.mockResolvedValue(animJob("succeeded", { source_id: ANIM_SOURCE }));
    api.getAnimatedSource.mockResolvedValue(animSource("indexed", [{ id: ANIM_SCENE }]));
    api.insertScenes.mockRejectedValue(new Error("Failed to fetch"));
    await openAnim();
    fireEvent.click(templateButton(/Logo 3D/));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush();
    expect(screen.getByRole("alert")).toHaveTextContent("Cảnh đã vào Kho nhưng chưa chèn được vào video");
    expect(onInserted).not.toHaveBeenCalled();
  });

  it("máy chủ báo cờ tắt (enabled=false): khối khoá, chỉ còn câu 'Chưa bật cảnh hoạt hoạ', không có nút tạo", async () => {
    api.getAnimatedOptions.mockResolvedValue({ ...ANIM_OPTIONS, enabled: false, disabled_reason: "Cảnh hoạt hoạ 3D đang tắt trên máy này: chưa dựng được." });
    await openAnim();
    expect(screen.getByText("Cảnh hoạt hoạ đang tắt trên máy này. Bạn vẫn có thể chọn cảnh từ Kho clip.")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Mẫu hoạt hoạ" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Thêm (miễn phí)" })).not.toBeInTheDocument();
    expect(api.createAnimatedScene).not.toHaveBeenCalled();
  });

  it("tạo gặp 409 animated_disabled: khối khoá lại với câu 'Chưa bật cảnh hoạt hoạ'", async () => {
    api.createAnimatedScene.mockRejectedValue(new ApiError(409, "Cảnh hoạt hoạ 3D đang tắt trên máy này: chưa dựng được.", undefined, "animated_disabled"));
    await openAnim();
    fireEvent.click(templateButton(/Logo 3D/));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush();
    expect(screen.getByText("Cảnh hoạt hoạ đang tắt trên máy này. Bạn vẫn có thể chọn cảnh từ Kho clip.")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Mẫu hoạt hoạ" })).not.toBeInTheDocument();
  });

  it("tạo gặp 409 thiếu nguồn: hiện lý do của máy chủ, nút bấm lại được", async () => {
    api.createAnimatedScene.mockRejectedValue(new ApiError(409, "Thiếu ở nguồn: chưa có địa chỉ quán.", undefined, "animated_unavailable"));
    await openAnim();
    fireEvent.click(templateButton(/Logo 3D/));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush();
    expect(screen.getByRole("alert")).toHaveTextContent("Thiếu ở nguồn: chưa có địa chỉ quán.");
    expect(screen.getByRole("button", { name: "Thêm (miễn phí)" })).toBeEnabled();
  });

  it("đọc mẫu lỗi: câu báo + nút Thử lại đọc lại", async () => {
    api.getAnimatedOptions.mockRejectedValueOnce(new Error("mạng"));
    await openAnim();
    expect(screen.getByRole("alert")).toHaveTextContent("Chưa đọc được các mẫu hoạt hoạ");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    await flush();
    expect(screen.getByRole("group", { name: "Mẫu hoạt hoạ" })).toBeInTheDocument();
  });

  it("đóng panel giữa chừng thì ngừng đọc và không chèn", async () => {
    api.createAnimatedScene.mockResolvedValue(animJob("queued"));
    api.getAnimatedJob.mockResolvedValue(animJob("running"));
    const view = open();
    tab("Hoạt hoạ");
    await flush();
    fireEvent.click(templateButton(/Logo 3D/));
    fireEvent.click(screen.getByRole("button", { name: "Thêm (miễn phí)" }));
    await flush(ANIM_POLL_MS);
    view.unmount();
    const calls = api.getAnimatedJob.mock.calls.length;
    await flush(ANIM_POLL_MS * 5);
    expect(api.getAnimatedJob.mock.calls.length).toBe(calls);
    expect(api.insertScenes).not.toHaveBeenCalled();
  });

  it("không có từ cấm hay mã kỹ thuật ở các mẫu, mẫu thiếu nguồn và khối khoá", async () => {
    const { container } = render(<AddScenePanel title="t" timelineId={detail.id} clips={detail.lineage.clips} index={2} onClose={onClose} onInserted={onInserted} />);
    tab("Hoạt hoạ");
    await flush();
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});

describe("Tab Hoạt hoạ: lưới cảnh ứng viên của mẫu ảnh bay, nút 'Bỏ cảnh này' / 'Dùng lại' (J4-exclude-web)", () => {
  const S1 = "00000000-0000-4000-8000-0000000b0001";
  const S2 = "00000000-0000-4000-8000-0000000b0002";
  const S3 = "00000000-0000-4000-8000-0000000b0003";
  const S4 = "00000000-0000-4000-8000-0000000b0004";
  const thumb = (id: string) => `/api/media/keyframe-${id}-1`;
  const cand = (scene_id: string, dish: string, excluded = false) => ({ scene_id, dish, excluded, thumbnail_url: thumb(scene_id) });
  const carousel = (candidates: ReturnType<typeof cand>[], extra: Record<string, unknown> = {}) =>
    animTemplate("dish_carousel", "Ảnh món bay 3D", { needs_dish: true, dishes: ["Chả cá lăng"], candidates, ...extra });
  const optionsWith = (candidates: ReturnType<typeof cand>[], extra: Record<string, unknown> = {}) => ({
    ...ANIM_OPTIONS,
    templates: [animTemplate("logo3d", "Logo 3D"), carousel(candidates, extra)],
  });
  const CANDIDATES = [cand(S1, "Chả cá lăng"), cand(S2, "Chả cá lăng"), cand(S3, "Chả cá lăng", true)];
  const out = (scene: string, excluded: boolean) => ({ template: "dish_carousel", scene_id: scene, excluded, changed: true, excluded_scenes: excluded ? [scene] : [] });

  beforeEach(() => {
    vi.useFakeTimers();
    api.getAnimatedOptions.mockResolvedValue(optionsWith(CANDIDATES));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const flush = async (ms = 0) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  };
  const openCarousel = async (dish = "Chả cá lăng") => {
    open();
    tab("Hoạt hoạ");
    await flush();
    fireEvent.click(within(screen.getByRole("group", { name: "Mẫu hoạt hoạ" })).getByRole("button", { name: /Ảnh món bay 3D/ }));
    if (dish) fireEvent.change(screen.getByLabelText("Món của cảnh"), { target: { value: dish } });
  };
  const grid = () => screen.getByRole("list", { name: "Cảnh ứng viên của món Chả cá lăng" });
  const cards = () => within(grid()).getAllByRole("listitem");

  it("chưa chọn món: có câu nhắc chọn món, chưa có thẻ ảnh nào (chưa cảnh nào bị bỏ); mẫu khác (Logo 3D) không có lưới", async () => {
    api.getAnimatedOptions.mockResolvedValue(optionsWith(CANDIDATES.map((c) => ({ ...c, excluded: false }))));
    await openCarousel("");
    expect(screen.getByText("Chọn món để xem các cảnh ứng viên.")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: /Cảnh ứng viên/ })).not.toBeInTheDocument();
    fireEvent.click(within(screen.getByRole("group", { name: "Mẫu hoạt hoạ" })).getByRole("button", { name: /Logo 3D/ }));
    expect(screen.queryByText("Chọn món để xem các cảnh ứng viên.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Bỏ cảnh này" })).not.toBeInTheDocument();
  });

  it("chọn món: mỗi cảnh một thẻ ảnh (đúng ảnh của máy chủ); cảnh đã bỏ mờ, có nhãn 'Đã bỏ' và nút 'Dùng lại'", async () => {
    await openCarousel();
    const list = cards();
    expect(list).toHaveLength(3);
    expect(list.map((card) => card.querySelector("img")?.getAttribute("src"))).toEqual([thumb(S1), thumb(S2), thumb(S3)]);
    expect(within(list[0]).getByRole("button", { name: "Bỏ cảnh này" })).toBeEnabled();
    expect(within(list[0]).queryByText("Đã bỏ")).not.toBeInTheDocument();
    expect(list[0]).toHaveAttribute("data-excluded", "false");
    expect(list[2]).toHaveAttribute("data-excluded", "true");
    expect(within(list[2]).getByText("Đã bỏ")).toBeInTheDocument();
    expect(within(list[2]).getByRole("button", { name: "Dùng lại" })).toBeEnabled();
    expect(within(list[2]).queryByRole("button", { name: "Bỏ cảnh này" })).not.toBeInTheDocument();
    expect(list[2].querySelector("img")?.className).toMatch(/opacity-/);
  });

  it("'Bỏ cảnh này': gọi máy chủ với đúng mẫu và cảnh, thẻ chuyển sang 'Đã bỏ', rồi đọc lại danh sách mẫu", async () => {
    api.excludeAnimatedScene.mockResolvedValue(out(S1, true));
    await openCarousel();
    api.getAnimatedOptions.mockClear();
    api.getAnimatedOptions.mockResolvedValue(optionsWith([cand(S1, "Chả cá lăng", true), cand(S2, "Chả cá lăng"), cand(S3, "Chả cá lăng", true)]));
    fireEvent.click(within(cards()[0]).getByRole("button", { name: "Bỏ cảnh này" }));
    await flush();
    expect(api.excludeAnimatedScene).toHaveBeenCalledWith("dish_carousel", S1);
    expect(api.getAnimatedOptions).toHaveBeenCalledTimes(1);
    expect(cards()[0]).toHaveAttribute("data-excluded", "true");
    expect(within(cards()[0]).getByRole("button", { name: "Dùng lại" })).toBeInTheDocument();
    // món vẫn đang chọn, ô chọn món không bị đặt lại
    expect(screen.getByLabelText("Món của cảnh")).toHaveValue("Chả cá lăng");
  });

  it("'Dùng lại': gọi máy chủ xoá việc bỏ cảnh, thẻ sáng lại với nút 'Bỏ cảnh này'", async () => {
    api.restoreAnimatedScene.mockResolvedValue(out(S3, false));
    await openCarousel();
    api.getAnimatedOptions.mockResolvedValue(optionsWith(CANDIDATES.map((c) => ({ ...c, excluded: false }))));
    fireEvent.click(within(cards()[2]).getByRole("button", { name: "Dùng lại" }));
    await flush();
    expect(api.restoreAnimatedScene).toHaveBeenCalledWith("dish_carousel", S3);
    expect(cards()[2]).toHaveAttribute("data-excluded", "false");
    expect(within(cards()[2]).getByRole("button", { name: "Bỏ cảnh này" })).toBeInTheDocument();
  });

  it("trong lúc chờ máy chủ, nút của thẻ đó khoá (không bấm hai lần)", async () => {
    let finish: (value: unknown) => void = () => undefined;
    api.excludeAnimatedScene.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    await openCarousel();
    fireEvent.click(within(cards()[0]).getByRole("button", { name: "Bỏ cảnh này" }));
    await flush();
    expect(within(cards()[0]).getByRole("button", { name: "Bỏ cảnh này" })).toBeDisabled();
    fireEvent.click(within(cards()[0]).getByRole("button", { name: "Bỏ cảnh này" }));
    expect(api.excludeAnimatedScene).toHaveBeenCalledTimes(1);
    await act(async () => {
      finish(out(S1, true));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(cards()[0]).toHaveAttribute("data-excluded", "true");
  });

  it("máy chủ báo lỗi: câu tiếng Việt, thẻ giữ nguyên trạng thái cũ", async () => {
    api.excludeAnimatedScene.mockRejectedValue(new Error("Failed to fetch"));
    await openCarousel();
    fireEvent.click(within(cards()[0]).getByRole("button", { name: "Bỏ cảnh này" }));
    await flush();
    expect(screen.getByRole("alert")).toHaveTextContent("Chưa lưu được thay đổi này. Thử lại sau.");
    expect(cards()[0]).toHaveAttribute("data-excluded", "false");
    expect(within(cards()[0]).getByRole("button", { name: "Bỏ cảnh này" })).toBeEnabled();
  });

  it("món chỉ còn 1 cảnh sạch (không còn trong danh sách món): vẫn hiện thẻ đã bỏ để bấm 'Dùng lại'", async () => {
    api.getAnimatedOptions.mockResolvedValue(
      optionsWith([cand(S1, "Chả cá lăng"), cand(S3, "Chả cá lăng", true), cand(S4, "Bún đậu"), cand(S2, "Bún đậu", true)], { dishes: [], available: false, reason: "Thiếu ở nguồn: chưa món nào có đủ hai cảnh." })
    );
    open();
    tab("Hoạt hoạ");
    await flush();
    const dishCard = screen.getByRole("list", { name: "Cảnh ứng viên của món Bún đậu" });
    expect(within(dishCard).getAllByRole("listitem")).toHaveLength(2);
    expect(within(dishCard).getByRole("button", { name: "Dùng lại" })).toBeEnabled();
    expect(screen.getByRole("list", { name: "Cảnh ứng viên của món Chả cá lăng" })).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Cảnh ứng viên của món Chả cá lăng" })).getAllByRole("listitem")).toHaveLength(2);
  });

  it("hiện cảnh báo của máy chủ cho mẫu ảnh bay; cảnh báo có từ cấm thì thay bằng câu dự phòng", async () => {
    api.getAnimatedOptions.mockResolvedValue(optionsWith(CANDIDATES, { warning: "Máy chưa có phần đọc chữ nên khung ảnh bay chưa được kiểm chữ: xem kỹ rồi bấm Bỏ cảnh này nếu có chữ lạ." }));
    await openCarousel();
    expect(screen.getByText(/Máy chưa có phần đọc chữ nên khung ảnh bay chưa được kiểm chữ/)).toBeInTheDocument();
  });

  it("cảnh báo có từ cấm không hiện nguyên văn", async () => {
    api.getAnimatedOptions.mockResolvedValue(optionsWith(CANDIDATES, { warning: "Chưa chạy được storyboard của job này." }));
    await openCarousel();
    expect(screen.queryByText(/storyboard/)).not.toBeInTheDocument();
    expect(screen.getByText("Máy chưa kiểm được chữ trên các khung ảnh: hãy xem kỹ rồi bấm Bỏ cảnh này nếu có chữ lạ.")).toBeInTheDocument();
  });

  it("không có từ cấm hay mã kỹ thuật ở lưới cảnh ứng viên", async () => {
    await openCarousel();
    const container = screen.getByRole("list", { name: "Cảnh ứng viên của món Chả cá lăng" }).closest("section") ?? document.body;
    expectNoBannedWords(container as HTMLElement);
    expectNoTechnicalCode(container as HTMLElement);
  });
});

describe("Tab Cảnh AI Flow (gói theo chỗ trong video)", () => {
  const openFlow = async (index = 2, clips = detail.lineage.clips) => {
    open(index, clips);
    tab("Cảnh AI Flow");
    return screen.findByText("Tình huống của cảnh");
  };
  const pickSituation = () => fireEvent.change(screen.getByLabelText("Tình huống của cảnh"), { target: { value: "dao_chao" } });

  it("mở tab mới đọc lựa chọn Flow và gói của video này (không đọc kiểm kho); nói rõ chỗ chèn; có nhãn Cảnh do AI tạo", async () => {
    const list = detail.lineage.clips.map((clip) => ({ ...clip }));
    list[1] = { ...list[1], source_out_ms: 3000 }; // giữa cảnh 0..6000: ảnh khung 2 trong 3 ảnh
    list[2] = { ...list[2], source_in_ms: 0 }; // đầu cảnh: ảnh khung 1
    await openFlow(2, list);
    expect(api.getFlowOptions).toHaveBeenCalledTimes(1);
    expect(api.getTimelineFlowJobs).toHaveBeenCalledWith(detail.id);
    expect(screen.getByText("Cảnh do AI tạo")).toBeInTheDocument();
    expect(screen.getByText("Cảnh AI sẽ vào giữa cảnh 2 và cảnh 3.")).toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.getByAltText("Khung đầu")).toHaveAttribute("src", keyframeUrl(FIXTURE_IDS.scenes[1], 2));
    expect(screen.getByAltText("Khung cuối")).toHaveAttribute("src", keyframeUrl(FIXTURE_IDS.scenes[2], 1));
  });

  it("nút tạo khoá tới khi chọn tình huống; chưa bấm đồng ý thì không gọi API tạo", async () => {
    await openFlow();
    const create = screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" });
    expect(create).toBeDisabled();
    expect(screen.getByText("Chọn tình huống để tiếp tục.")).toBeInTheDocument();
    pickSituation();
    expect(create).toBeEnabled();
    fireEvent.click(create);
    expect(screen.getByRole("group", { name: "Xác nhận tốn lượt" })).toHaveTextContent("10 lượt mỗi lần tạo");
    expect(api.createTimelineFlowJob).not.toHaveBeenCalled();
  });

  it("bấm Thôi hoặc Esc: đóng hộp hỏi, KHÔNG gọi API tạo", async () => {
    await openFlow();
    pickSituation();
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" }));
    fireEvent.click(screen.getByRole("button", { name: "Thôi" }));
    expect(screen.queryByRole("group", { name: "Xác nhận tốn lượt" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" }));
    fireEvent.keyDown(screen.getByRole("group", { name: "Xác nhận tốn lượt" }), { key: "Escape" });
    expect(screen.queryByRole("group", { name: "Xác nhận tốn lượt" })).not.toBeInTheDocument();
    expect(api.createTimelineFlowJob).not.toHaveBeenCalled();
  });

  it("Đồng ý dùng lượt: tạo đúng một gói theo route của video với insert_at là khe đang chọn, rồi hiện thẻ gói", async () => {
    api.createTimelineFlowJob.mockResolvedValue(job());
    await openFlow();
    pickSituation();
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" }));
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý, dùng 10 lượt" }));
    await screen.findByRole("region", { name: "Gói cảnh AI" });
    expect(api.createTimelineFlowJob).toHaveBeenCalledTimes(1);
    expect(api.createTimelineFlowJob).toHaveBeenCalledWith(detail.id, { insert_at: 2, situation: "dao_chao", confirm_cost: true });
    const region = screen.getByRole("region", { name: "Gói cảnh AI" });
    expect(within(region).getByText("Chờ bạn chạy Flow")).toBeInTheDocument();
    expect(within(region).getByText("Cảnh do AI tạo")).toBeInTheDocument();
    expect(within(region).getByText(/Chỗ giữa cảnh 2 và cảnh 3/)).toBeInTheDocument();
    expect(within(region).getByText(/Mở Google Flow trong Chrome/)).toBeInTheDocument();
    expect(within(region).getByText("flow-jobs/goi-1")).toBeInTheDocument();
  });

  it("máy chủ từ chối: hiện câu tiếng Việt, không có thẻ gói", async () => {
    api.createTimelineFlowJob.mockRejectedValue(new ApiError(409, "Bản nháp đã được duyệt đạt chuẩn; không thể sửa nội dung.", "timeline_approved", "timeline_approved"));
    await openFlow();
    pickSituation();
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" }));
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý, dùng 10 lượt" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("đã được duyệt đạt chuẩn");
    expect(screen.queryByRole("region", { name: "Gói cảnh AI" })).not.toBeInTheDocument();
  });

  it("khe ở đầu hoặc cuối video: nói cần nằm giữa hai cảnh, nút tạo khoá, không bịa khung hình", async () => {
    for (const at of [0, 4]) {
      const view = open(at);
      tab("Cảnh AI Flow");
      expect(await screen.findByText(/giữa hai cảnh có sẵn/)).toBeInTheDocument();
      pickSituation();
      expect(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" })).toBeDisabled();
      expect(screen.queryByAltText("Khung đầu")).not.toBeInTheDocument();
      view.unmount();
    }
  });

  it("video không có cảnh nào bên cạnh: không có khung hình làm mốc, nút tạo khoá", async () => {
    open(0, []);
    tab("Cảnh AI Flow");
    expect(await screen.findByText(/giữa hai cảnh có sẵn/)).toBeInTheDocument();
    pickSituation();
    expect(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" })).toBeDisabled();
  });

  it("cảnh làm mốc không có ảnh khung thì nói rõ và khoá nút tạo", async () => {
    const list = detail.lineage.clips.map((clip) => ({ ...clip }));
    list[1] = { ...list[1], scene: { ...list[1].scene!, keyframe_urls: [] } };
    open(2, list);
    tab("Cảnh AI Flow");
    expect(await screen.findByText(/chưa có ảnh khung/)).toBeInTheDocument();
    pickSituation();
    expect(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" })).toBeDisabled();
  });

  it("chỗ này đã có gói chờ thì khoá nút tạo; gói ở chỗ khác thì không khoá", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job({ insert_at: 2 })]);
    await openFlow(2);
    pickSituation();
    expect(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" })).toBeDisabled();
    expect(screen.getByText(/đã có gói đang chờ bạn chạy Flow/)).toBeInTheDocument();
  });

  it("gói ở chỗ khác không khoá chỗ này", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job({ insert_at: 3 })]);
    await openFlow(2);
    pickSituation();
    expect(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" })).toBeEnabled();
  });

  it("đọc thông tin lỗi thì có nút Thử lại", async () => {
    api.getFlowOptions.mockRejectedValueOnce(new Error("Failed to fetch"));
    open();
    tab("Cảnh AI Flow");
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa đọc được thông tin cảnh AI");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    expect(await screen.findByText("Tình huống của cảnh")).toBeInTheDocument();
  });

  it("gói đang chờ: nhập clip gửi đúng tệp theo mã ý tưởng của gói; tệp không phải video thì không gọi API", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job()]);
    api.importFlowClip.mockResolvedValue({ id: "x" });
    await openFlow();
    const input = screen.getByLabelText("Chọn clip Flow đã lưu cho chỗ giữa cảnh 2 và cảnh 3");
    fireEvent.change(input, { target: { files: [new File(["x"], "ghi-chu.txt", { type: "text/plain" })] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Hãy chọn tệp video");
    expect(api.importFlowClip).not.toHaveBeenCalled();
    const clip = new File(["abc"], "canh-ai.mp4", { type: "video/mp4" });
    fireEvent.change(input, { target: { files: [clip] } });
    await waitFor(() => expect(api.importFlowClip).toHaveBeenCalledWith(detail.concept_id, JOB_ID, clip));
    expect(await screen.findByText(/Đã gửi clip, đang nhập vào Kho/)).toBeInTheDocument();
    expect(screen.getByText("Đang chèn cảnh…")).toBeInTheDocument();
  });

  it("Bỏ qua gói này gọi cancel rồi gói thành Đã bỏ qua; Làm mới đọc lại gói đã nhập", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job()]);
    api.cancelFlowJob.mockResolvedValue(job({ status: "cancelled" }));
    await openFlow();
    fireEvent.click(screen.getByRole("button", { name: "Bỏ qua gói này" }));
    expect(await screen.findByText("Đã bỏ qua")).toBeInTheDocument();
    expect(api.cancelFlowJob).toHaveBeenCalledWith(detail.concept_id, JOB_ID);
    api.getTimelineFlowJobs.mockResolvedValue([job({ status: "imported" })]);
    fireEvent.click(screen.getByRole("button", { name: "Làm mới" }));
    expect(await screen.findByText("Đã nhập vào Kho")).toBeInTheDocument();
    expect(screen.getByText(/tìm ở tab Kho/)).toBeInTheDocument();
  });
});

describe("Tab Cảnh AI Flow: sau khi nhập clip, đọc lại gói và làm mới video khi cảnh đã vào", () => {
  const FLOW_SCENE = "00000000-0000-4000-8000-000000000888";
  const afterInsert = () => {
    const next = makeEditorTimeline();
    const clip = { ...next.lineage.clips[0], scene_id: FLOW_SCENE, index: 2 };
    next.lineage.clips.splice(2, 0, clip);
    return next;
  };

  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const flush = async (ms = 0) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  };

  it("gửi clip: hiện Đang chèn cảnh…, cứ vài giây đọc lại gói; gói có inserted thì đọc lại video và báo lên trên đúng một lần", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job()]);
    api.importFlowClip.mockResolvedValue({ id: "x" });
    const next = afterInsert();
    api.getTimeline.mockResolvedValue(next);
    const onFlowInserted = vi.fn();
    render(
      <AddScenePanel title="t" timelineId={detail.id} clips={detail.lineage.clips} index={2} onClose={onClose} onInserted={onInserted} onFlowInserted={onFlowInserted} />
    );
    tab("Cảnh AI Flow");
    await flush();
    const input = screen.getByLabelText("Chọn clip Flow đã lưu cho chỗ giữa cảnh 2 và cảnh 3");
    fireEvent.change(input, { target: { files: [new File(["abc"], "a.mp4", { type: "video/mp4" })] } });
    await flush();
    expect(screen.getByText("Đang chèn cảnh…")).toBeInTheDocument();
    const reads = api.getTimelineFlowJobs.mock.calls.length;
    await flush(FLOW_POLL_MS);
    expect(api.getTimelineFlowJobs.mock.calls.length).toBe(reads + 1);
    expect(onFlowInserted).not.toHaveBeenCalled();
    expect(api.getTimeline).not.toHaveBeenCalled();

    api.getTimelineFlowJobs.mockResolvedValue([job({ status: "imported", inserted: [FLOW_SCENE] })]);
    await flush(FLOW_POLL_MS);
    expect(api.getTimeline).toHaveBeenCalledWith(detail.id);
    expect(onFlowInserted).toHaveBeenCalledTimes(1);
    expect(onFlowInserted).toHaveBeenCalledWith(next, [FLOW_SCENE]);
    expect(screen.queryByText("Đang chèn cảnh…")).not.toBeInTheDocument();
    expect(screen.getByText("Cảnh đã vào video.")).toBeInTheDocument();
    // Đã dừng đọc: chờ thêm vẫn không gọi thêm.
    const after = api.getTimelineFlowJobs.mock.calls.length;
    await flush(FLOW_POLL_MS * 3);
    expect(api.getTimelineFlowJobs.mock.calls.length).toBe(after);
    expect(onFlowInserted).toHaveBeenCalledTimes(1);
  });

  it("mở tab khi gói đã chèn cảnh mà video đang xem chưa có: làm mới video ngay, không cần gửi clip", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job({ status: "imported", inserted: [FLOW_SCENE] })]);
    api.getTimeline.mockResolvedValue(afterInsert());
    const onFlowInserted = vi.fn();
    render(
      <AddScenePanel title="t" timelineId={detail.id} clips={detail.lineage.clips} index={2} onClose={onClose} onInserted={onInserted} onFlowInserted={onFlowInserted} />
    );
    tab("Cảnh AI Flow");
    await flush();
    expect(onFlowInserted).toHaveBeenCalledTimes(1);
  });

  it("cảnh đã có trong video đang xem thì không đọc lại video", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job({ status: "imported", inserted: [FIXTURE_IDS.scenes[0]] })]);
    render(
      <AddScenePanel title="t" timelineId={detail.id} clips={detail.lineage.clips} index={2} onClose={onClose} onInserted={onInserted} onFlowInserted={vi.fn()} />
    );
    tab("Cảnh AI Flow");
    await flush();
    expect(api.getTimeline).not.toHaveBeenCalled();
  });

  it("chờ quá lâu thì thôi đọc lại và báo chủ bấm Làm mới", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job()]);
    api.importFlowClip.mockResolvedValue({ id: "x" });
    open();
    tab("Cảnh AI Flow");
    await flush();
    fireEvent.change(screen.getByLabelText("Chọn clip Flow đã lưu cho chỗ giữa cảnh 2 và cảnh 3"), {
      target: { files: [new File(["abc"], "a.mp4", { type: "video/mp4" })] },
    });
    await flush();
    await flush(FLOW_POLL_MS * (FLOW_POLL_MAX + 2));
    expect(screen.queryByText("Đang chèn cảnh…")).not.toBeInTheDocument();
    expect(screen.getByText(/Chưa thấy cảnh vào video/)).toBeInTheDocument();
    const reads = api.getTimelineFlowJobs.mock.calls.length;
    await flush(FLOW_POLL_MS * 5);
    expect(api.getTimelineFlowJobs.mock.calls.length).toBe(reads);
  });

  it("không đọc lại video được thì nói rõ, không báo lên trên", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job({ status: "imported", inserted: [FLOW_SCENE] })]);
    api.getTimeline.mockRejectedValue(new Error("Failed to fetch"));
    const onFlowInserted = vi.fn();
    render(
      <AddScenePanel title="t" timelineId={detail.id} clips={detail.lineage.clips} index={2} onClose={onClose} onInserted={onInserted} onFlowInserted={onFlowInserted} />
    );
    tab("Cảnh AI Flow");
    await flush();
    expect(screen.getByText(/chưa đọc lại được video/)).toBeInTheDocument();
    expect(onFlowInserted).not.toHaveBeenCalled();
  });
});

describe("Chữ cấm và mã kỹ thuật", () => {
  it("cả ba tab, kèm lời giải thích mở sẵn, không có từ cấm hay mã kỹ thuật", async () => {
    api.getTimelineFlowJobs.mockResolvedValue([job()]);
    api.searchLibrary.mockResolvedValue([hit(NEW_SCENE)]);
    const { container } = open();
    fireEvent.click(screen.getByRole("button", { name: "Giải thích thêm cảnh" }));
    fireEvent.change(screen.getByLabelText("Tìm cảnh trong Kho"), { target: { value: "nồi" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm cảnh" }));
    await screen.findByRole("list", { name: "Kết quả tìm trong Kho" });
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
    tab("Hoạt hoạ");
    expectNoBannedWords(container);
    tab("Cảnh AI Flow");
    await screen.findByText("Tình huống của cảnh");
    fireEvent.change(screen.getByLabelText("Tình huống của cảnh"), { target: { value: "dao_chao" } });
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" }));
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});
