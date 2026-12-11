import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as apiModule from "@/lib/api";
import { findBannedWords, TECHNICAL_CODE } from "@/lib/labels";
import * as labels from "@/lib/labels";
import * as aiProvider from "@/lib/aiProvider";
import * as aiCheck from "@/features/create/aiCheck";
import * as createText from "@/features/create/v3/createText";
import * as storyboardText from "@/features/create/storyboard/storyboardText";
import * as editorText from "@/features/editor/editorText";
import * as sceneText from "@/features/editor/scene/sceneText";
import * as stripText from "@/features/editor/strip/stripText";
import * as footerText from "@/features/editor/footer/footerText";
import * as addSceneText from "@/features/editor/addScene/addSceneText";
import * as transitionText from "@/features/editor/transition/transitionText";
import * as buildText from "@/features/editor/build/buildText";
import * as planText from "@/features/editor/plan/planText";
import * as suggest3dText from "@/features/editor/suggest3d/suggest3dText";
import * as steamText from "@/features/editor/steam/steamText";
import EditWorkspace from "@/features/editor/EditWorkspace";
import { asTimelineDetail, makeEditorTimeline, makeEditorTimelineWithSourceText, transitionRulesFixture } from "@/features/editor/editorFixtures";
import { optionsFixture } from "@/features/editor/transition/transitionFixtures";
import StoryboardView from "@/features/create/storyboard/StoryboardView";
import ClaudeWaitNotice from "@/features/jobs/ClaudeWaitNotice";
import { expectNoBannedWords, expectNoTechnicalCode, openAllHelp, visibleText } from "./visibleText";

// U12: chữ ở MỌI màn mới của giai đoạn B. Hai lớp: (1) mọi hằng chữ và hàm tạo chữ của các tệp chữ;
// (2) các màn thật được dựng với mọi nút "?" và popover mở sẵn.

const editorApi = vi.hoisted(() => ({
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
  insertScenes: vi.fn(),
}));
vi.mock("@/features/editor/addScene/addSceneApi", () => editorApi);
const transitionApi = vi.hoisted(() => ({ getFormatTransitions: vi.fn(), setTransitions: vi.fn() }));
vi.mock("@/features/editor/transition/transitionApi", () => transitionApi);
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getStoryboard: vi.fn(),
  getCoverage: vi.fn(),
  putSuggestionUse: vi.fn(),
  getSettings: vi.fn(),
  retryJob: vi.fn(),
  getTimelineDetail: vi.fn(),
  getClaims: vi.fn(),
  getMenuItems: vi.fn(),
  getReviewDetail: vi.fn(),
  getJobs: vi.fn(),
  getJobDetail: vi.fn(),
  getVoices: vi.fn(),
  approveClaim: vi.fn(),
  editClaim: vi.fn(),
}));
const flags = vi.hoisted(() => ({ editorV3: true, createV3: true, editorBatchRevise: true, editorBuildV3: true }));
vi.mock("@/lib/featureFlags", () => ({ featureFlags: flags }));
const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/", useSearchParams: () => new URLSearchParams() }));
const api = vi.mocked(apiModule);

/* ---------- Lớp 1: mọi hằng chữ ---------- */

const PROVIDERS: aiProvider.AiProviderInfo[] = [
  { name: "claude", label: "Claude", experimental: false },
  { name: "codex", label: "Codex", experimental: true },
  { name: "agy", label: "Antigravity", experimental: true },
];
const SAMPLE_ARGS: unknown[][] = [[], [1], [3], [2, 5], ["Bún chả"], [{ label: "Bún chả" }], [PROVIDERS[1]], [PROVIDERS[1], 3]];

/** Every string a text module can say: constants, values of tables, and what its functions return for a few sample arguments. */
function collect(value: unknown, found: string[], depth = 0): void {
  if (depth > 4 || value === null || value === undefined) return;
  if (typeof value === "string") found.push(value);
  else if (Array.isArray(value)) for (const item of value) collect(item, found, depth + 1);
  else if (typeof value === "function") {
    for (const args of SAMPLE_ARGS) {
      try {
        collect((value as (...rest: unknown[]) => unknown)(...args), found, depth + 1);
      } catch {
        /* the sample arguments do not fit this function */
      }
    }
  } else if (typeof value === "object" && !(value instanceof RegExp)) for (const item of Object.values(value)) collect(item, found, depth + 1);
}

const isDisplayText = (text: string) => !text.startsWith("/") && !text.startsWith("http") && /\s|[À-ỹ]/.test(text);

const TEXT_MODULES: Record<string, Record<string, unknown>> = {
  editorText,
  sceneText,
  stripText,
  footerText,
  addSceneText,
  transitionText,
  buildText,
  planText,
  suggest3dText,
  steamText,
  storyboardText,
  createText,
  aiCheck,
  aiProvider: Object.fromEntries(Object.entries(aiProvider).filter(([name]) => !/^(loadAiProvider|useAiProvider|resetAiProviderCache|countAiJobsInFlight)$/.test(name))),
  labels: Object.fromEntries(Object.entries(labels).filter(([name]) => !/^(BANNED_WORDS|TECHNICAL_CODE|findBannedWords)$/.test(name))),
};

describe("U12: mọi hằng chữ của màn mới không có từ cấm và không lộ mã", () => {
  for (const [name, exported] of Object.entries(TEXT_MODULES)) {
    it(`${name}`, () => {
      const strings: string[] = [];
      collect(exported, strings);
      const shown = strings.filter(isDisplayText);
      expect(shown.length).toBeGreaterThan(3);
      for (const text of shown) {
        expect(findBannedWords(text), text).toEqual([]);
        expect(text.match(new RegExp(TECHNICAL_CODE.source, "g")) ?? [], text).toEqual([]);
      }
    });
  }
});

describe("U12: nhãn theo nhà cung cấp AI", () => {
  it("mỗi nhà cung cấp có đủ năm thông báo, nêu đúng tên và không từ cấm", () => {
    for (const info of PROVIDERS) {
      const notices = Object.values(aiProvider.AI_NOTICE).map((make) => make(info));
      expect(notices).toHaveLength(5);
      for (const { title, text } of notices) {
        expect(title + text).toContain(info.label);
        expect(findBannedWords(title + text)).toEqual([]);
      }
      expect(aiProvider.aiDisplayName(info)).toContain(info.label);
    }
  });
});

/* ---------- Lớp 2: màn thật, mở sẵn mọi "?" và popover ---------- */

const goFull = () => fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));

describe("U12: màn biên tập với mọi nút ? và popover mở", () => {
  beforeEach(() => {
    for (const fn of [...Object.values(editorApi), ...Object.values(transitionApi)]) fn.mockReset();
    transitionApi.getFormatTransitions.mockResolvedValue(optionsFixture());
    editorApi.getFlowOptions.mockResolvedValue({
      balance: "Thiếu ở nguồn",
      cost_credits: 10,
      cost_label: "10 lượt mỗi lần tạo",
      owner_steps: [],
      warnings: [],
      situations: [{ key: "dao_chao", label: "Đảo chảo", seconds: 6, use_when: "Khung đầu và cuối đều có món đang đảo.", risk: "AI hay làm nguyên liệu bay mất." }],
    });
    editorApi.getTimelineFlowJobs.mockResolvedValue([]);
    editorApi.getAnimatedOptions.mockResolvedValue({
      enabled: true,
      disabled_reason: null,
      label: "Cảnh hoạt hoạ do máy dựng",
      seconds: [2, 3, 5],
      templates: [
        { id: "intro_card", label: "Thẻ mở đầu", note: "Tên quán lấy từ Cài đặt.", needs_dish: false, available: true, reason: null, dishes: [] },
        { id: "place_card", label: "Thẻ địa chỉ quán", note: "", needs_dish: false, available: false, reason: "Thiếu ở nguồn: chưa có địa chỉ quán.", dishes: [] },
        {
          id: "dish_carousel",
          label: "Ảnh món bay 3D",
          note: "",
          needs_dish: true,
          available: false,
          reason: "Thiếu ở nguồn: chưa món nào có đủ hai cảnh.",
          dishes: [],
          warning: "Máy chưa có phần đọc chữ nên khung ảnh bay chưa được kiểm chữ: xem kỹ rồi bấm Bỏ cảnh này nếu có chữ lạ.",
          candidates: [
            { dish: "Chả cá lăng", scene_id: "00000000-0000-4000-8000-0000000c0001", thumbnail_url: "/api/media/keyframe-c1-1", excluded: false },
            { dish: "Chả cá lăng", scene_id: "00000000-0000-4000-8000-0000000c0002", thumbnail_url: "/api/media/keyframe-c2-1", excluded: true },
          ],
        },
      ],
    });
  });

  it("khung biên tập, hai chế độ, popover chuyển cảnh, chọn Đổi cảnh, thêm cảnh (ba tab)", async () => {
    const { container } = render(
      <EditWorkspace detail={asTimelineDetail(makeEditorTimelineWithSourceText())} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} />
    );
    expect(openAllHelp(container)).toBeGreaterThanOrEqual(3);
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);

    goFull();
    openAllHelp(container);
    expectNoBannedWords(container);

    fireEvent.click(screen.getAllByTestId("transition-diamond")[0]);
    const box = await screen.findByRole("dialog", { name: "Chuyển từ cảnh 1 sang cảnh 2" });
    await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
    fireEvent.keyDown(box, { key: "Escape" });

    fireEvent.click(screen.getByRole("button", { name: "Đổi cảnh" }));
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);

    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh vào giữa cảnh 2 và 3" }));
    openAllHelp(container);
    expectNoBannedWords(container);
    fireEvent.click(screen.getByRole("button", { name: "Hoạt hoạ" }));
    await screen.findByRole("group", { name: "Mẫu hoạt hoạ" });
    openAllHelp(container);
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
    fireEvent.click(screen.getByRole("button", { name: "Cảnh AI Flow" }));
    await screen.findByText("Tình huống của cảnh");
    openAllHelp(container);
    fireEvent.change(screen.getByLabelText("Tình huống của cảnh"), { target: { value: "dao_chao" } });
    fireEvent.click(screen.getByRole("button", { name: "Tạo cảnh AI (10 lượt)" }));
    expect(screen.getByRole("group", { name: "Xác nhận tốn lượt" })).toBeInTheDocument();
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});

describe("U12: bảng phân cảnh với ? mở và hộp xác nhận chip Flow", () => {
  const shot = (index: number, over: Partial<apiModule.StoryboardShotOut> = {}): apiModule.StoryboardShotOut =>
    ({
      index,
      role: "food",
      source: "library",
      scene_id: `s${index}`,
      keyframe_url: `/api/media/keyframe-${index + 1}`,
      content: `Nội dung cảnh ${index + 1}`,
      on_screen_text: null,
      look: null,
      effect: null,
      transition: "dissolve",
      duration_ms: 2000,
      suggestions: [],
      warnings: [],
      ...over,
    }) as apiModule.StoryboardShotOut;
  const board = {
    concept_id: "c1",
    status: "shortlisted",
    pillar: "food_craving",
    format: "story",
    concept_summary: "Đôi tay cuốn chả\nHook: Mỗi chiếc chả đều cuốn bằng tay\nKể chuyện.",
    summary: "Kể chuyện chả lá lốt từ đôi tay người bếp.",
    shots: [
      shot(0, { on_screen_text: "Mỗi chiếc chả", effect: "push_in", look: "warm_bloom", transition: "whip" }),
      shot(1, {
        effect: "rack_focus",
        suggestions: [
          { kind: "threejs", value: "sparks2", reason: "Lửa to", used: false },
          { kind: "flow", value: "Cận cảnh tay cuốn chả", reason: "Kho chưa có", used: false },
        ],
      }),
      shot(2, { transition: null }),
    ],
    duration_ms: 6000,
    visual_plan: { font_pack: "vi_an" },
    coverage: { ok: true, covered: [], missing: [], unverified_dishes: [], offers: [] },
    approved: false,
    approve_blocked: null,
    review: null,
  } as unknown as apiModule.StoryboardOut;
  const concept = { id: "c1", status: "proposed", format: "story", summary: "Đôi tay cuốn chả\nHook: Mỗi chiếc chả\nKể chuyện chả lá lốt." } as apiModule.ConceptOut;

  it("giải thích mở sẵn, hộp hỏi lượt của chip Flow nói đúng: chưa tạo ngay", async () => {
    api.getStoryboard.mockResolvedValue(board);
    const { container } = render(<StoryboardView conceptId="c1" concept={concept} onJob={vi.fn()} />);
    await screen.findByRole("list", { name: "Các cảnh của ý tưởng" });
    expect(openAllHelp(container)).toBeGreaterThanOrEqual(1);
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
    fireEvent.click(screen.getAllByRole("button", { name: "Dùng" })[1]);
    const confirm = screen.getByRole("group", { name: "Xác nhận tốn lượt" });
    expect(confirm).toHaveTextContent("Sẽ cần khoảng 10 lượt khi tạo cảnh này bằng Flow. Chưa tạo ngay.");
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});

describe("U12: thông báo chờ theo nhà cung cấp AI", () => {
  it("chờ hạn mức của từng AI: nêu đúng tên, không từ cấm", async () => {
    for (const info of PROVIDERS) {
      aiProvider.resetAiProviderCache();
      api.getSettings.mockResolvedValue({
        effective: { ai_provider: info.name, ai_provider_label: info.label, ai_provider_experimental: info.experimental },
      } as unknown as apiModule.SettingsOut);
      const job = { id: "j1", kind: "concept_generate", status: "queued", attempt: 0, max_attempts: 3, created_at: "2026-12-10T03:00:00Z", last_error: null, waiting_until: "2026-12-10T06:32:00Z" } as apiModule.JobOut;
      const { container, unmount } = render(<ClaudeWaitNotice jobs={[job]} onRetried={() => {}} />);
      await waitFor(() => expect(screen.getByTestId("claude-wait")).toHaveTextContent(info.label));
      expectNoBannedWords(container);
      expectNoTechnicalCode(container);
      expect(visibleText(container)).toContain(info.label);
      await act(async () => {});
      unmount();
    }
    aiProvider.resetAiProviderCache();
  });
});

/* ---------- Lớp 3: "Dựng & duyệt" của màn Biên tập ---------- */

/** Màn "Dựng & duyệt" (U13-theme: màn cũ sau cờ; U-render: màn mới theo mock của Neon), mở thẳng bằng initialView="dung". */
const review = (status: apiModule.RenderStatus, over: Partial<apiModule.ReviewDetail> = {}): apiModule.ReviewDetail =>
  ({
    id: "r-1",
    timeline_id: "tl",
    title: "Video thử",
    status,
    hook: "Móc câu",
    caption: "Lời đăng bài",
    hashtags: ["#ViAn"],
    preview_url: "/api/media/r-1-preview",
    review_url: "/api/media/r-1-review",
    download_url: null,
    caption_url: null,
    cover_url: null,
    updated_at: "2026-11-06T03:30:00Z",
    warnings: [],
    technical: {},
    editorial: null,
    lineage: { clips: [], timeline_id: "tl" },
    history: [],
    last_error: null,
    ...over,
  }) as unknown as apiModule.ReviewDetail;

const claimOf = (over: Partial<apiModule.ClaimView>): apiModule.ClaimView =>
  ({ index: 0, text: "Chả cá lăng cuốn tay", kind: "dish_name", dish_name: "Chả cá lăng", evidence: [], human_review: false, approved: false, blocking: false, ...over }) as apiModule.ClaimView;

const open = async (
  renderStatus: apiModule.RenderStatus | null,
  options: { voiceover?: boolean; claims?: apiModule.ClaimView[]; voices?: apiModule.VoiceOut[]; warnings?: string[] } = {}
) => {
  const base = makeEditorTimeline({ render_id: renderStatus ? "r-1" : null, render_status: renderStatus });
  const audio = base.data.tracks.audio;
  const detail = { ...base, data: { ...base.data, tracks: { ...base.data.tracks, audio: { ...audio, voiceover: { ...audio.voiceover, enabled: options.voiceover ?? false } } } } };
  api.getTimelineDetail.mockResolvedValue(detail as unknown as apiModule.TimelineDetail);
  api.getClaims.mockResolvedValue(options.claims ?? []);
  api.getMenuItems.mockResolvedValue([{ id: "m1" }] as never);
  api.getVoices.mockResolvedValue(options.voices ?? []);
  api.getJobs.mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
  if (renderStatus) api.getReviewDetail.mockResolvedValue(review(renderStatus, { warnings: options.warnings ?? [] }));
  return render(<EditWorkspace detail={asTimelineDetail(detail as never)} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} initialView="dung" batchRevise />);
};

describe("Dựng & duyệt cũ (sau cờ editorBuildV3): không lộ từ cấm, không lộ mã kỹ thuật", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.editorBuildV3 = false;
  });

  it("chưa dựng (Xem kịch bản), mở sẵn mọi \"?\"", async () => {
    const { container } = await open(null);
    await screen.findByRole("button", { name: "Dựng video" });
    await act(async () => openAllHelp(container));
    expect(screen.getAllByRole("note").length).toBeGreaterThan(0);
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });

  it("đã dựng, chờ duyệt (Dựng & tải), mở sẵn mọi \"?\" và hộp Báo sai", async () => {
    const { container } = await open("awaiting_human_review");
    await screen.findByTestId("review-video-player");
    await act(async () => openAllHelp(container));
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
    fireEvent.click(screen.getByRole("button", { name: /Báo sai/ }));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeInTheDocument());
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });

  it("đã duyệt (Tải về): không lộ từ cấm", async () => {
    const { container } = await open("approved");
    await screen.findByRole("heading", { name: "Dựng & tải" });
    await act(async () => openAllHelp(container));
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});

describe("Dựng & duyệt mới (U-render): không lộ từ cấm, không lộ mã kỹ thuật", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.editorBuildV3 = true;
  });

  const voices = [{ id: "v1", display_name: "Nữ miền Bắc", active: true, has_sample: true, sample_url: "/api/media/s1", language: "vi", provider: "gemini", voice: "x" }] as apiModule.VoiceOut[];
  const claims = [claimOf({ index: 0 }), claimOf({ index: 1, dish_name: "Thịt kho", text: "Thịt kho trứng", human_review: true, blocking: true }), claimOf({ index: 2, dish_name: null, text: "Món gì đó", human_review: true, blocking: true })];
  const check = (container: HTMLElement) => {
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  };

  it("chưa dựng: món chưa xác nhận chặn nút, có lý do và có chưa rõ món", async () => {
    const { container } = await open(null, { voiceover: true, voices, claims });
    await screen.findByTestId("render-blockers");
    await screen.findByTestId("voice-item");
    check(container);
  });

  it("đang dựng", async () => {
    api.getJobDetail.mockResolvedValue(null as never);
    const { container } = await open("technical_qc", { claims: [claimOf({ index: 0 })] });
    await screen.findByText(/AI đang kiểm tra hình và tiếng/);
    check(container);
  });

  it("dựng lỗi", async () => {
    const { container } = await open("failed");
    await screen.findByText("Chưa dựng được bản xem thử");
    check(container);
  });

  it("chờ duyệt: hai lựa chọn Yêu cầu sửa / Duyệt, nhắc món chưa rõ, hộp từ chối và hộp Báo sai", async () => {
    const { container } = await open("awaiting_human_review", { voiceover: true, voices, claims });
    await screen.findByTestId("review-video-player");
    await screen.findByRole("group", { name: "Lý do cần sửa" });
    check(container);
    fireEvent.click(screen.getByRole("button", { name: "Duyệt bản này" }));
    await screen.findByTestId("unclear-dish-warning");
    check(container);
    fireEvent.click(screen.getByRole("button", { name: "Từ chối video này" }));
    await screen.findByLabelText("Lý do từ chối (bắt buộc)");
    check(container);
    fireEvent.click(screen.getByRole("button", { name: "Báo sai" }));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeInTheDocument());
    check(container);
  });

  it("video im, không lời đọc", async () => {
    const { container } = await open("awaiting_human_review", { voiceover: false });
    await screen.findByText("Video không có lời đọc");
    check(container);
  });

  it("đã duyệt: tải về", async () => {
    const { container } = await open("approved");
    await screen.findByRole("region", { name: "Tải về" });
    check(container);
  });

  it("đã sửa tên món khi đã có bản dựng: lời nhắc dựng lại", async () => {
    const { container } = await open("rejected", { claims: [claimOf({ index: 0 })] });
    api.editClaim.mockResolvedValue([claimOf({ index: 0, dish_name: "Nem", human_review: true, blocking: true })]);
    fireEvent.change(await screen.findByRole("textbox", { name: "Tên món 1" }), { target: { value: "Nem" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu tên" }));
    await screen.findByTestId("rebuild-notice");
    check(container);
  });
});
