import React from "react";
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { findBannedWords } from "@/lib/labels";
import {
  AI_NOTICE,
  aiErrorKind,
  aiErrorNotice,
  AI_LOCK_TEXT,
  AI_PROVIDER_OPTIONS,
  aiFailureMessage,
  aiFailureNotice,
  aiWaitNotice,
  CHECK_CONNECTION_LABEL,
  countAiJobsInFlight,
  DEFAULT_AI_PROVIDER,
  EXPERIMENTAL_TAG,
  aiDisplayName,
  aiWaitFallback,
  aiWaitingBadge,
  healthView,
  loadAiProvider,
  providerFromSettings,
  resetAiProviderCache,
  useAiProvider,
  type AiProviderInfo,
} from "./aiProvider";
import ClaudeWaitNotice from "@/features/jobs/ClaudeWaitNotice";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getSettings: vi.fn(),
  getJobs: vi.fn(),
  retryJob: vi.fn(),
}));

const CLAUDE: AiProviderInfo = { name: "claude", label: "Claude", experimental: false };
const CODEX: AiProviderInfo = { name: "codex", label: "Codex", experimental: true };
const AGY: AiProviderInfo = { name: "agy", label: "Antigravity", experimental: true };
const ALL = [CLAUDE, CODEX, AGY];

const settingsOf = (info: AiProviderInfo) =>
  ({
    effective: { ai_provider: info.name, ai_provider_label: info.label, ai_provider_experimental: info.experimental },
    overrides: {},
    editable: [],
    secrets_configured: {},
  }) as unknown as api.SettingsOut;

const waiting = (last_error: string | null): api.JobOut => ({
  id: "job-1",
  kind: "concept_generate",
  status: "queued",
  attempt: 0,
  max_attempts: 3,
  created_at: "2026-12-10T03:00:00Z",
  last_error,
  waiting_until: "2026-12-10T06:32:00Z",
});

beforeEach(() => {
  resetAiProviderCache();
  vi.mocked(api.getSettings).mockReset();
});
afterEach(() => resetAiProviderCache());

describe("aiProvider: tên AI từ /settings", () => {
  it("đọc tên và nhãn thử nghiệm của từng AI", () => {
    for (const info of ALL) expect(providerFromSettings(settingsOf(info))).toEqual(info);
  });

  it("thiếu hoặc hỏng thì dùng Claude", () => {
    for (const bad of [undefined, null, 5, {}, { effective: null }, { effective: {} }, { effective: { ai_provider: "codex" } }, { effective: { ai_provider: "codex", ai_provider_label: "  " } }]) {
      expect(providerFromSettings(bad)).toEqual(DEFAULT_AI_PROVIDER);
    }
  });

  it("AI thử nghiệm có kèm chữ 'thử nghiệm', Claude thì không", () => {
    expect(aiDisplayName(CLAUDE)).toBe("Claude");
    expect(aiDisplayName(CODEX)).toBe("Codex (thử nghiệm)");
    expect(aiDisplayName(AGY)).toBe("Antigravity (thử nghiệm)");
    expect(EXPERIMENTAL_TAG).toBe("thử nghiệm");
  });
});

describe("aiProvider: chữ đổi theo AI và không có từ cấm", () => {
  it("nhãn chờ và câu dự phòng nêu đúng tên AI", () => {
    expect(aiWaitingBadge(CLAUDE)).toBe("Đang chờ Claude");
    expect(aiWaitingBadge(CODEX)).toBe("Đang chờ Codex");
    expect(aiWaitingBadge(AGY)).toBe("Đang chờ Antigravity");
    expect(aiWaitFallback(AGY)).toContain("tài khoản Antigravity");
    expect(aiWaitFallback(AGY)).not.toContain("Claude");
    expect(aiWaitFallback(CLAUDE)).toBe(
      "AI đang chờ tài khoản Claude. Hệ thống sẽ tự chạy lại; nếu đã đổi sang tài khoản khác, bấm Thử lại ngay."
    );
  });

  it("các thông báo theo AI (nhan-B mục H) nêu đúng tên và không từ cấm", () => {
    for (const info of ALL) {
      const notices = [
        AI_NOTICE.limitWait(info),
        AI_NOTICE.notLoggedIn(info),
        AI_NOTICE.timedOut(info),
        AI_NOTICE.connected(info),
        AI_NOTICE.notConnected(info),
      ];
      for (const { title, text } of notices) {
        expect(title).toContain(info.label);
        expect(text).toContain(info.label);
        expect(findBannedWords(title + " " + text)).toEqual([]);
        expect(title.split(/\s+/).length).toBeLessThanOrEqual(6);
      }
      if (info.name !== "claude") {
        for (const { title, text } of notices) expect(title + text).not.toContain("Claude");
      }
    }
    expect(AI_NOTICE.limitWait(CODEX)).toEqual({
      title: "Chờ hạn mức Codex",
      text: "Codex tạm hết lượt, máy sẽ tự chạy lại sau.",
    });
    expect(AI_NOTICE.notConnected(AGY).title).toBe("Chưa nối được Antigravity");
    expect(CHECK_CONNECTION_LABEL).toBe("Kiểm tra kết nối");
  });

  it("kết quả Kiểm tra kết nối: tiêu đề theo AI, câu của máy chủ đã lọc, ghi chú chất lượng", () => {
    const ok = healthView({ label: "Codex", experimental: true, ok: true, detail: "Codex chạy được (phiên bản 0.171.0), đã đăng nhập.", note: null });
    expect(ok).toEqual({ ok: true, title: "Kết nối Codex ổn (thử nghiệm)", detail: "Codex chạy được (phiên bản 0.171.0), đã đăng nhập.", note: null });
    const bad = healthView({ label: "Claude", experimental: false, ok: false, detail: "Không tìm thấy Claude Code trên máy này.", note: "Nhà cung cấp này không đọc được ảnh nên chất lượng có thể thấp hơn." });
    expect(bad.title).toBe("Chưa nối được Claude");
    expect(bad.note).toBe("Nhà cung cấp này không đọc được ảnh nên chất lượng có thể thấp hơn.");
    // A technical sentence from the server is replaced by the plain one.
    const tech = healthView({ label: "agy", experimental: true, ok: false, detail: "lỗi trong tiến_trình_con", note: null });
    expect(tech.detail).toBe("Không liên lạc được agy. Hãy kiểm tra lại kết nối.");
    expect(findBannedWords(tech.title + tech.detail)).toEqual([]);
  });
});

describe("aiProvider: thông báo lỗi nguồn AI dễ hiểu (H3)", () => {
  it("đọc mã lý do thật của máy chủ: hết lượt, chưa đăng nhập, quá lâu, còn lại là lỗi khác", () => {
    for (const reason of ["claude_usage_limit", "codex_usage_limit", "agy_usage_limit", "ai_usage_limit", "ProviderUsageLimit", "ClaudeUsageLimitError"]) expect(aiErrorKind(reason), reason).toBe("limit");
    for (const reason of ["claude_login", "codex_login", "agy_login", "ai_login", "ProviderNotLoggedIn", "ClaudeNotLoggedInError"]) expect(aiErrorKind(reason), reason).toBe("login");
    for (const reason of ["ProviderTimeout", "ClaudeTimeoutError", "CodexTimeoutError", "AgyTimeoutError", "claude_timeout"]) expect(aiErrorKind(reason), reason).toBe("timeout");
    for (const reason of ["claude", "ai", "ProviderProcess", "", null, undefined, "gì đó lạ"]) expect(aiErrorKind(reason), String(reason)).toBe("other");
  });

  it("cả ba nguồn: nêu đúng tên AI, có đủ bốn tình huống, không từ cấm, không nêu AI khác", () => {
    for (const info of ALL) {
      for (const reason of ["claude_usage_limit", "claude_login", "ProviderTimeout", "ProviderProcess"]) {
        const { title, text } = aiErrorNotice(info, reason);
        expect(title).toContain(info.label);
        expect(text).toContain(info.label);
        expect(text).toMatch(/Thử lại/);
        expect(findBannedWords(title + " " + text)).toEqual([]);
        if (info.name !== "claude") expect(title + text).not.toContain("Claude");
      }
    }
  });

  it("chữ đúng bản Hydrogen viết, tên AI lấy theo nhãn thật; tiêu đề giữ nhãn đã có", () => {
    expect(aiErrorNotice(CLAUDE, "claude_usage_limit")).toEqual({
      title: AI_NOTICE.limitWait(CLAUDE).title,
      text: "Claude tạm hết lượt dùng. Đợi tới giờ mở lại lượt rồi bấm Thử lại.",
    });
    expect(aiErrorNotice(CODEX, "codex_login")).toEqual({
      title: AI_NOTICE.notLoggedIn(CODEX).title,
      text: "Tài khoản Codex chưa đăng nhập trên máy. Hãy đăng nhập lại Codex rồi bấm Thử lại.",
    });
    expect(aiErrorNotice(AGY, "AgyTimeoutError")).toEqual({
      title: AI_NOTICE.timedOut(AGY).title,
      text: "Antigravity trả lời quá lâu. Hãy bấm Thử lại; nếu vẫn chậm, thử rút gọn nội dung yêu cầu rồi thử lại.",
    });
    expect(aiErrorNotice(CODEX, "ProviderProcess").text).toBe("Codex gặp trục trặc khi xử lý. Hãy bấm Thử lại, hoặc kiểm tra lại mạng và tài khoản Codex.");
  });
});

describe("aiProvider: việc đang chờ có mã lý do (wait_reason)", () => {
  it("hai biến thể hết lượt: việc đang chờ nói 'máy tự chạy lại', job đã thất bại chỉ nói đợi tới giờ mở lại lượt", () => {
    expect(aiWaitNotice(CLAUDE, "claude_usage_limit")?.text).toBe(
      "Claude tạm hết lượt dùng. Hãy đợi một lúc để máy tự chạy lại, hoặc kiểm tra tài khoản Claude rồi bấm Thử lại."
    );
    expect(aiErrorNotice(CODEX, "ai_usage_limit").text).toBe(
      "Codex tạm hết lượt dùng. Đợi tới giờ mở lại lượt rồi bấm Thử lại."
    );
    for (const info of ALL) {
      expect(aiErrorNotice(info, "ai_usage_limit").text).not.toContain("máy");
      expect(aiErrorNotice(info, "ai_usage_limit").text).toContain(info.label);
      expect(aiErrorNotice(info, "ai_usage_limit").text).toContain("Đợi tới giờ mở lại lượt");
      expect(aiWaitNotice(info, "ai_usage_limit")?.text).toContain("máy tự chạy lại");
    }
    expect(aiFailureNotice(AGY, "agy_usage_limit")?.text).toBe(
      "Antigravity tạm hết lượt dùng. Đợi tới giờ mở lại lượt rồi bấm Thử lại."
    );
    expect(aiFailureNotice(AGY, "ai")).toBeNull();
  });

  it("chỉ mã thuộc hết lượt, chưa đăng nhập, quá lâu mới có thông báo; mã chung hay không có thì không", () => {
    expect(aiWaitNotice(CODEX, "codex_usage_limit")).toEqual(aiErrorNotice(CODEX, "codex_usage_limit", "waiting"));
    expect(aiWaitNotice(AGY, "agy_login")?.title).toBe(AI_NOTICE.notLoggedIn(AGY).title);
    expect(aiWaitNotice(CLAUDE, "ai")).toBeNull();
    expect(aiWaitNotice(CLAUDE, "claude")).toBeNull();
    expect(aiWaitNotice(CLAUDE, null)).toBeNull();
    expect(aiWaitNotice(CLAUDE, undefined)).toBeNull();
  });

  it("việc chờ có mã thì nêu thông báo theo loại và giữ câu có giờ chạy lại của máy chủ", async () => {
    vi.mocked(api.getSettings).mockResolvedValue(settingsOf(CODEX));
    const sentence = "Tài khoản Codex đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.";
    render(<ClaudeWaitNotice jobs={[{ ...waiting(sentence), wait_reason: "codex_usage_limit" }]} onRetried={() => {}} />);
    const box = await screen.findByTestId("claude-wait");
    expect(box).toHaveTextContent("Codex tạm hết lượt dùng");
    expect(box).toHaveTextContent("Hệ thống sẽ tự chạy lại lúc 13:32");
    expect(box).not.toHaveTextContent("Claude");
    expect(findBannedWords(box.textContent ?? "")).toEqual([]);
  });
});

describe("aiProvider: job lỗi có mã (error_code)", () => {
  it("mã hết lượt, chưa đăng nhập, quá lâu nêu thông báo của AI đang dùng; mã khác giữ câu của job", () => {
    expect(aiFailureMessage(CODEX, { error_code: "ai_usage_limit", last_error: "kỹ thuật" }, "dự phòng")).toEqual({
      text: aiErrorNotice(CODEX, "ai_usage_limit").text,
      menuLink: false,
    });
    expect(aiFailureMessage(AGY, { error_code: "ai_login", last_error: null }, "dự phòng").text).toContain("Antigravity chưa đăng nhập");
    expect(aiFailureMessage(CLAUDE, { error_code: "ai_timeout", last_error: null }, "dự phòng").text).toContain("Claude trả lời quá lâu");
    expect(aiFailureMessage(CLAUDE, { error_code: "ai_other", last_error: "Máy chưa làm xong việc này." }, "dự phòng").text).toBe(
      "Máy chưa làm xong việc này."
    );
    expect(aiFailureMessage(CLAUDE, { error_code: null, last_error: null }, "dự phòng").text).toBe("dự phòng");
    for (const info of ALL) expect(findBannedWords(aiFailureMessage(info, { error_code: "ai_login", last_error: null }, "").text)).toEqual([]);
  });
});

describe("aiProvider: hỏi máy chủ", () => {
  it("hỏi một lần rồi nhớ; lỗi thì dùng Claude và không ném lỗi", async () => {
    vi.mocked(api.getSettings).mockResolvedValue(settingsOf(CODEX));
    expect(await loadAiProvider()).toEqual(CODEX);
    expect(await loadAiProvider()).toEqual(CODEX);
    expect(api.getSettings).toHaveBeenCalledTimes(1);

    resetAiProviderCache();
    vi.mocked(api.getSettings).mockRejectedValue(new Error("mất mạng"));
    expect(await loadAiProvider()).toEqual(DEFAULT_AI_PROVIDER);
  });

  it("hook chỉ hỏi khi được bật", async () => {
    vi.mocked(api.getSettings).mockResolvedValue(settingsOf(AGY));
    const off = renderHook(() => useAiProvider(false));
    expect(off.result.current).toEqual(DEFAULT_AI_PROVIDER);
    expect(api.getSettings).not.toHaveBeenCalled();
    const on = renderHook(() => useAiProvider(true));
    await waitFor(() => expect(on.result.current).toEqual(AGY));
  });
});

describe("ClaudeWaitNotice theo AI đang dùng", () => {
  it("không có câu của máy chủ thì câu dự phòng nêu Codex, không nêu Claude", async () => {
    vi.mocked(api.getSettings).mockResolvedValue(settingsOf(CODEX));
    render(<ClaudeWaitNotice jobs={[waiting(null)]} onRetried={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("claude-wait")).toHaveTextContent("tài khoản Codex"));
    expect(screen.getByTestId("claude-wait")).not.toHaveTextContent("Claude");
    expect(screen.getByTestId("claude-wait")).toHaveAttribute("data-provider", "codex");
  });

  it("có câu của máy chủ thì hiện đúng câu đó", async () => {
    vi.mocked(api.getSettings).mockResolvedValue(settingsOf(AGY));
    const sentence = "Tài khoản Antigravity đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. Nếu đã đổi sang tài khoản khác, bấm Thử lại.";
    render(<ClaudeWaitNotice jobs={[waiting(sentence)]} onRetried={() => {}} />);
    expect(await screen.findByText(sentence)).toBeInTheDocument();
  });

  it("không có việc chờ thì không hỏi máy chủ", async () => {
    render(<ClaudeWaitNotice jobs={[]} onRetried={() => {}} />);
    await act(async () => {});
    expect(api.getSettings).not.toHaveBeenCalled();
  });

  it("không hỏi được máy chủ thì vẫn hiện câu dự phòng (Claude)", async () => {
    vi.mocked(api.getSettings).mockRejectedValue(new Error("x"));
    render(<ClaudeWaitNotice jobs={[waiting(null)]} onRetried={() => {}} />);
    expect(await screen.findByTestId("claude-wait")).toHaveTextContent("tài khoản Claude");
  });
});


describe("countAiJobsInFlight: việc AI đang chạy hoặc đang xếp hàng (khoá đổi nguồn AI)", () => {
  const job = (over: Partial<api.JobOut>): api.JobOut => ({ ...waiting(null), waiting_until: null, ...over });
  const page = (items: api.JobOut[]): api.JobPage => ({ items, total: items.length, limit: 50, offset: 0 }) as api.JobPage;
  const answer = (table: Record<string, api.JobOut[]>) =>
    vi.mocked(api.getJobs).mockImplementation(async (params) => page(table[`${params?.kind}:${params?.status}`] ?? []));

  beforeEach(() => {
    vi.mocked(api.getJobs).mockReset();
  });

  it("không có việc nào thì 0", async () => {
    answer({});
    expect(await countAiJobsInFlight()).toBe(0);
  });

  it("hỏi riêng từng loại việc AI (viết kịch bản/sửa, kiểm duyệt) và từng trạng thái chạy, xếp hàng", async () => {
    answer({});
    await countAiJobsInFlight();
    const asked = vi.mocked(api.getJobs).mock.calls.map(([p]) => `${p?.kind}:${p?.status}`).sort();
    expect(asked).toEqual(["concept_generate:queued", "concept_generate:running", "editorial_qc:queued", "editorial_qc:running"]);
  });

  it("việc đang chạy và việc xếp hàng đều được đếm", async () => {
    answer({
      "concept_generate:running": [job({ id: "a", status: "running" })],
      "concept_generate:queued": [job({ id: "b" })],
      "editorial_qc:running": [job({ id: "c", kind: "editorial_qc", status: "running" })],
    });
    expect(await countAiJobsInFlight()).toBe(3);
  });

  it("việc đang chờ AI hết lượt (có giờ chạy lại) không khoá, để còn đổi sang AI khác", async () => {
    answer({ "concept_generate:queued": [job({ id: "w", waiting_until: "2026-12-10T06:32:00Z" })] });
    expect(await countAiJobsInFlight()).toBe(0);
  });

  it("máy chủ không trả lời thì báo lỗi, không đoán", async () => {
    vi.mocked(api.getJobs).mockImplementation(async () => {
      throw new Error("x");
    });
    await expect(countAiJobsInFlight()).rejects.toThrow("x");
  });
});

describe("AI_PROVIDER_OPTIONS và câu khoá", () => {
  it("ba nguồn, tên khớp máy chủ, hai nguồn sau là thử nghiệm", () => {
    expect(AI_PROVIDER_OPTIONS).toEqual([CLAUDE, CODEX, AGY]);
  });

  it("câu khoá đúng lời chủ chốt và không có từ cấm", () => {
    expect(AI_LOCK_TEXT).toBe("AI đang làm việc khác, hãy đổi nguồn sau khi xong.");
    expect(findBannedWords(AI_LOCK_TEXT)).toEqual([]);
  });
});
