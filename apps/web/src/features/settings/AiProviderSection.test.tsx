import { readFileSync } from "node:fs";
import path from "node:path";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AiProviderSection from "./AiProviderSection";
import * as api from "@/lib/api";
import type { AiHealthOut, JobOut, SettingsOut } from "@/lib/api";
import { AI_LOCK_TEXT, resetAiProviderCache } from "@/lib/aiProvider";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";

vi.mock("@/lib/api");

const settingsOf = (provider: "claude" | "codex" | "agy", editable = ["tiktok_channel_url", "ai_provider"]): SettingsOut => ({
  editable,
  effective: {
    ai_provider: provider,
    ai_provider_label: { claude: "Claude", codex: "Codex", agy: "Antigravity" }[provider],
    ai_provider_experimental: provider !== "claude",
  },
  overrides: {},
  secrets_configured: {},
});

const job = (over: Partial<JobOut>): JobOut => ({
  id: "j1",
  kind: "concept_generate",
  status: "running",
  attempt: 1,
  max_attempts: 3,
  created_at: "2026-12-10T03:00:00Z",
  last_error: null,
  waiting_until: null,
  ...over,
});
const page = (items: JobOut[]) => ({ items, total: items.length, limit: 50, offset: 0 }) as api.JobPage;

/** getJobs answers by kind and status; anything not listed has no jobs. */
const jobsAre = (table: Record<string, JobOut[]> = {}) =>
  vi.mocked(api.getJobs).mockImplementation(async (params) => page(table[`${params?.kind}:${params?.status}`] ?? []));

const health = (over: Partial<AiHealthOut> = {}): AiHealthOut => ({
  provider: "codex",
  label: "Codex",
  experimental: true,
  ok: true,
  detail: "Codex đã đăng nhập, bản 1.2.3.",
  version: "1.2.3",
  supports_images: true,
  ...over,
});

const radio = (name: RegExp | string) => screen.getByRole("radio", { name });
const saveButton = () => screen.getByRole("button", { name: "Lưu nguồn AI" });
const checkButton = () => screen.getByRole("button", { name: "Kiểm tra kết nối" });
const settled = async () => {
  await act(async () => {});
};

beforeEach(() => {
  vi.clearAllMocks();
  resetAiProviderCache();
  jobsAre();
});

describe("Nguồn AI viết kịch bản (Cài đặt)", () => {
  it("hiện ba nguồn đúng nhãn, đánh dấu nguồn đang dùng, nút Lưu chưa bấm được", async () => {
    const { container } = render(<AiProviderSection settings={settingsOf("claude")} />);
    await settled();
    const group = screen.getByRole("radiogroup", { name: "Nguồn AI viết kịch bản" });
    expect(within(group).getAllByRole("radio")).toHaveLength(3);
    expect(radio(/^Claude/)).toBeChecked();
    expect(radio("Codex · thử nghiệm")).not.toBeChecked();
    expect(radio("Antigravity · thử nghiệm")).not.toBeChecked();
    expect(saveButton()).toBeDisabled();
    expect(checkButton()).toBeEnabled();
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });

  it("đang dùng Codex thì Codex được chọn sẵn", async () => {
    render(<AiProviderSection settings={settingsOf("codex")} />);
    await settled();
    expect(radio("Codex · thử nghiệm")).toBeChecked();
  });

  it("đổi nguồn: kiểm tra trước (validate) rồi lưu (PUT) bằng giá trị chuẩn hoá, báo lên trên, quên bản nhớ của tên AI", async () => {
    const saved = settingsOf("codex");
    vi.mocked(api.validateSettings).mockResolvedValue({ valid: true, errors: [], normalized: { ai_provider: "codex" } });
    vi.mocked(api.updateSettings).mockResolvedValue(saved);
    const onSaved = vi.fn();
    render(<AiProviderSection settings={settingsOf("claude")} onSaved={onSaved} />);
    await settled();

    fireEvent.click(radio("Codex · thử nghiệm"));
    expect(radio("Codex · thử nghiệm")).toBeChecked();
    fireEvent.click(saveButton());

    await waitFor(() => expect(api.updateSettings).toHaveBeenCalledWith({ values: { ai_provider: "codex" } }));
    expect(api.validateSettings).toHaveBeenCalledWith({ values: { ai_provider: "codex" } });
    expect(vi.mocked(api.validateSettings).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.updateSettings).mock.invocationCallOrder[0]);
    expect(onSaved).toHaveBeenCalledWith(saved);
    expect(await screen.findByText("Đã đổi nguồn AI sang Codex.")).toBeInTheDocument();
  });

  it("validate báo lỗi: hiện lỗi, không gọi PUT", async () => {
    vi.mocked(api.validateSettings).mockResolvedValue({
      valid: false,
      errors: [{ key: "ai_provider", message: "phải là claude, codex hoặc agy" }],
      normalized: {},
    });
    const { container } = render(<AiProviderSection settings={settingsOf("claude")} />);
    await settled();
    fireEvent.click(radio("Antigravity · thử nghiệm"));
    fireEvent.click(saveButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa đổi được nguồn AI");
    expect(api.updateSettings).not.toHaveBeenCalled();
    expectNoTechnicalCode(container);
  });

  it("PUT bị từ chối: hiện câu dễ hiểu, không báo đã đổi", async () => {
    vi.mocked(api.validateSettings).mockResolvedValue({ valid: true, errors: [], normalized: { ai_provider: "agy" } });
    vi.mocked(api.updateSettings).mockRejectedValue(new Error("Failed to fetch"));
    const { container } = render(<AiProviderSection settings={settingsOf("claude")} />);
    await settled();
    fireEvent.click(radio("Antigravity · thử nghiệm"));
    fireEvent.click(saveButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa đổi được nguồn AI. Thử lại sau ít phút.");
    expect(screen.queryByText(/đã đổi nguồn ai/i)).not.toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("máy chủ không cho sửa ai_provider thì các ô chọn bị khoá", async () => {
    render(<AiProviderSection settings={settingsOf("claude", ["tiktok_channel_url"])} />);
    await settled();
    for (const r of screen.getAllByRole("radio")) expect(r).toBeDisabled();
    expect(saveButton()).toBeDisabled();
  });
});

describe("khoá đổi nguồn khi có việc AI đang chạy", () => {
  it.each([
    ["đang chạy", { "concept_generate:running": [job({})] }],
    ["đang xếp hàng", { "concept_generate:queued": [job({ status: "queued" })] }],
    ["kiểm duyệt đang chạy", { "editorial_qc:running": [job({ kind: "editorial_qc" })] }],
  ] as [string, Record<string, JobOut[]>][])("việc AI %s: khoá ô chọn và nút Lưu, nói rõ lý do", async (_name, table) => {
    jobsAre(table);
    const { container } = render(<AiProviderSection settings={settingsOf("claude")} />);
    expect(await screen.findByText(AI_LOCK_TEXT)).toBeInTheDocument();
    for (const r of screen.getAllByRole("radio")) expect(r).toBeDisabled();
    expect(saveButton()).toBeDisabled();
    expect(checkButton()).toBeEnabled();
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });

  it("việc đang chờ AI hết lượt không khoá: vẫn đổi sang AI khác được", async () => {
    jobsAre({ "concept_generate:queued": [job({ status: "queued", waiting_until: "2026-12-10T06:32:00Z" })] });
    render(<AiProviderSection settings={settingsOf("claude")} />);
    await settled();
    expect(screen.queryByText(AI_LOCK_TEXT)).not.toBeInTheDocument();
    expect(radio("Codex · thử nghiệm")).toBeEnabled();
  });

  it("lúc mở chưa có việc, nhưng lúc bấm Lưu đã có việc: không gọi PUT, hiện lý do khoá", async () => {
    render(<AiProviderSection settings={settingsOf("claude")} />);
    await settled();
    fireEvent.click(radio("Codex · thử nghiệm"));
    jobsAre({ "concept_generate:running": [job({})] });
    fireEvent.click(saveButton());
    expect(await screen.findByText(AI_LOCK_TEXT)).toBeInTheDocument();
    expect(api.validateSettings).not.toHaveBeenCalled();
    expect(api.updateSettings).not.toHaveBeenCalled();
    expect(radio("Codex · thử nghiệm")).toBeDisabled();
  });

  it("hết việc thì tự mở khoá (hỏi lại định kỳ)", async () => {
    vi.useFakeTimers();
    try {
      jobsAre({ "concept_generate:running": [job({})] });
      render(<AiProviderSection settings={settingsOf("claude")} />);
      await act(async () => {});
      expect(screen.getByText(AI_LOCK_TEXT)).toBeInTheDocument();
      jobsAre();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(11_000);
      });
      expect(screen.queryByText(AI_LOCK_TEXT)).not.toBeInTheDocument();
      expect(radio("Codex · thử nghiệm")).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("không hỏi được danh sách việc thì không đoán là có việc: không khoá", async () => {
    vi.mocked(api.getJobs).mockImplementation(async () => {
      throw new Error("x");
    });
    render(<AiProviderSection settings={settingsOf("claude")} />);
    await settled();
    expect(screen.queryByText(AI_LOCK_TEXT)).not.toBeInTheDocument();
    expect(radio("Codex · thử nghiệm")).toBeEnabled();
  });
});

describe("Kiểm tra kết nối", () => {
  it("kiểm tra nguồn đang chọn (chưa cần lưu) và hiện kết quả tốt kèm câu của máy chủ", async () => {
    vi.mocked(api.getAiHealth).mockResolvedValue(health());
    const { container } = render(<AiProviderSection settings={settingsOf("claude")} />);
    await settled();
    fireEvent.click(radio("Codex · thử nghiệm"));
    fireEvent.click(checkButton());
    const result = await screen.findByTestId("ai-health");
    expect(api.getAiHealth).toHaveBeenCalledWith("codex");
    expect(result).toHaveAttribute("data-ok", "true");
    expect(result).toHaveTextContent("Kết nối Codex ổn (thử nghiệm)");
    expect(result).toHaveTextContent("Codex đã đăng nhập, bản 1.2.3.");
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });

  it("chưa nối được: tiêu đề báo lỗi, câu của máy chủ, ghi chú chất lượng khi AI không đọc được ảnh", async () => {
    vi.mocked(api.getAiHealth).mockResolvedValue(
      health({ ok: false, detail: "Codex chưa đăng nhập. Hãy đăng nhập lại.", note: "Nhà cung cấp này không đọc được ảnh nên chất lượng có thể thấp hơn.", supports_images: false })
    );
    render(<AiProviderSection settings={settingsOf("codex")} />);
    await settled();
    fireEvent.click(checkButton());
    const result = await screen.findByTestId("ai-health");
    expect(result).toHaveAttribute("data-ok", "false");
    expect(result).toHaveTextContent("Chưa nối được Codex");
    expect(result).toHaveTextContent("Codex chưa đăng nhập. Hãy đăng nhập lại.");
    expect(result).toHaveTextContent("chất lượng có thể thấp hơn");
  });

  it("câu của máy chủ có từ kỹ thuật thì thay bằng câu dự phòng", async () => {
    vi.mocked(api.getAiHealth).mockResolvedValue(health({ ok: false, detail: "login_failed at /api/job" }));
    const { container } = render(<AiProviderSection settings={settingsOf("codex")} />);
    await settled();
    fireEvent.click(checkButton());
    await screen.findByTestId("ai-health");
    expect(screen.getByTestId("ai-health")).toHaveTextContent("Không liên lạc được Codex. Hãy kiểm tra lại kết nối.");
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });

  it("không gọi được máy chủ: nói chưa nối được AI đang chọn bằng lời thường", async () => {
    vi.mocked(api.getAiHealth).mockRejectedValue(new Error("Failed to fetch"));
    const { container } = render(<AiProviderSection settings={settingsOf("claude")} />);
    await settled();
    fireEvent.click(radio("Antigravity · thử nghiệm"));
    fireEvent.click(checkButton());
    const result = await screen.findByTestId("ai-health");
    expect(result).toHaveAttribute("data-ok", "false");
    expect(result).toHaveTextContent("Chưa nối được Antigravity (thử nghiệm)");
    expect(result).toHaveTextContent("Không liên lạc được Antigravity. Hãy kiểm tra lại kết nối.");
    expectNoBannedWords(container);
  });

  it("đang kiểm tra: nút báo đang kiểm tra và không bấm thêm; đổi nguồn thì kết quả cũ biến mất", async () => {
    let resolve: (h: AiHealthOut) => void = () => {};
    vi.mocked(api.getAiHealth).mockImplementation(() => new Promise<AiHealthOut>((r) => (resolve = r)));
    render(<AiProviderSection settings={settingsOf("codex")} />);
    await settled();
    fireEvent.click(checkButton());
    expect(screen.getByRole("button", { name: "Đang kiểm tra…" })).toBeDisabled();
    await act(async () => resolve(health()));
    expect(await screen.findByTestId("ai-health")).toBeInTheDocument();
    fireEvent.click(radio(/^Claude/));
    expect(screen.queryByTestId("ai-health")).not.toBeInTheDocument();
  });
});

describe("màu v3", () => {
  it("chỉ dùng token màu v3 (ed-*), không dùng lớp màu cũ slate/orange/...", () => {
    const text = readFileSync(path.resolve(__dirname, "AiProviderSection.tsx"), "utf8");
    const OLD_COLOR = /(?<![\w-])(?:(?:hover|focus|disabled|placeholder|focus-visible):)*(?:bg|text|border|ring|from|to|via|fill|stroke|shadow|outline|accent)-(?:slate|gray|zinc|orange|amber|yellow|emerald|green|red|rose|sky|blue|indigo|white)(?:-\d+)?(?:\/\d+)?(?![\w-])/g;
    expect(text.match(OLD_COLOR) ?? []).toEqual([]);
    expect(text).toMatch(/bg-ed-panel/);
  });
});
