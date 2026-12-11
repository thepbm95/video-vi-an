import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CreateVideoView from "./CreateVideoView";
import * as api from "@/lib/api";

const replace = vi.hoisted(() => vi.fn());
// Các test cũ chạy với cờ TẮT (③ ④ ở màn này); test của U13 bật cờ editorV3.
const flags = vi.hoisted(() => ({ editorV3: false, createV3: false, editorBatchRevise: false }));
vi.mock("@/lib/featureFlags", () => ({ featureFlags: flags }));
vi.mock("next/navigation", async () => ({
  useSearchParams: (await import("@/test/searchParamsMock")).useSearchParams,
  useRouter: () => ({ push: vi.fn(), replace, prefetch: vi.fn(), back: vi.fn(), forward: vi.fn() }),
  usePathname: () => "/",
}));
vi.mock("@/lib/api");
vi.mock("./CreateReminders", () => ({ default: () => null }));
vi.mock("./StepDescribe", () => ({
  default: ({ onQueued }: { onQueued: (job: { id: string }) => void }) => (
    <button onClick={() => onQueued({ id: "job-9" })}>stub-describe</button>
  ),
}));
vi.mock("./StepIdeas", () => ({
  default: (p: {
    jobId: string | null;
    conceptId: string | null;
    onOpenScript: (id: string, mode?: "push" | "replace") => void;
    onRetried?: (job: { id: string }) => void;
  }) => (
    <div>
      {`stub-ideas job=${p.jobId} concept=${p.conceptId}`}
      <button onClick={() => p.onOpenScript("tl-5")}>open-script</button>
      <button onClick={() => p.onOpenScript("tl-5", "replace")}>auto-open-script</button>
      <button onClick={() => p.onRetried?.({ id: "job-2" })}>retried-job-2</button>
    </div>
  ),
}));
vi.mock("./StepScript", () => ({
  default: (p: { timelineId: string; onRenderQueued: (job: { id: string }) => void; onOpenRender: () => void }) => (
    <div>
      {`stub-script ${p.timelineId}`}
      <button onClick={() => p.onRenderQueued({ id: "job-r" })}>queue-render</button>
      <button onClick={p.onOpenRender}>open-render</button>
    </div>
  ),
}));
vi.mock("./StepRender", () => ({
  default: (p: { timelineId: string; renderJobId: string | null; onBackToScript: () => void }) => (
    <div>
      {`stub-render ${p.timelineId} job=${p.renderJobId}`}
      <button onClick={p.onBackToScript}>back</button>
    </div>
  ),
}));

const goTo = (url: string) => window.history.replaceState(null, "", url);
const query = () => Object.fromEntries(new URLSearchParams(window.location.search));

describe("CreateVideoView: một trang, 4 bước, bước nằm trên đường dẫn", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.editorV3 = false;
    goTo("/");
  });
  afterEach(() => goTo("/"));

  it("mặc định là bước ① Mô tả; gửi xong chuyển sang ② và ghi job vào đường dẫn", async () => {
    render(<CreateVideoView />);
    fireEvent.click(await screen.findByRole("button", { name: "stub-describe" }));
    expect(query()).toEqual({ step: "ideas", job: "job-9" });
    expect(screen.getByText("stub-ideas job=job-9 concept=null")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "② Chọn ý tưởng" })).toHaveAttribute("aria-current", "step");
  });

  it("tải lại khi đang chờ ý tưởng vẫn về bước ②", async () => {
    goTo("/?job=job-1");
    render(<CreateVideoView />);
    expect(await screen.findByText("stub-ideas job=job-1 concept=null")).toBeInTheDocument();
  });

  it("mở một kịch bản: chưa dựng thì bước ③, đã có video thì bước ④", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValueOnce({ render_status: null } as api.TimelineDetail);
    goTo("/?timeline=tl-1");
    const { unmount } = render(<CreateVideoView />);
    expect(await screen.findByText("stub-script tl-1")).toBeInTheDocument();
    unmount();

    vi.mocked(api.getTimelineDetail).mockResolvedValueOnce({ render_status: "awaiting_human_review" } as api.TimelineDetail);
    render(<CreateVideoView />);
    expect(await screen.findByText("stub-render tl-1 job=null")).toBeInTheDocument();
  });

  it("③ → bấm dựng thì sang ④ với job dựng; nút quay lại về ③; Back của trình duyệt cũng đúng bước", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue({ render_status: null } as api.TimelineDetail);
    goTo("/?step=ideas");
    render(<CreateVideoView />);
    fireEvent.click(await screen.findByRole("button", { name: "open-script" }));
    expect(query()).toEqual({ step: "script", timeline: "tl-5" });
    fireEvent.click(await screen.findByRole("button", { name: "queue-render" }));
    expect(query()).toEqual({ step: "render", job: "job-r", timeline: "tl-5" });
    expect(await screen.findByText("stub-render tl-5 job=job-r")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "back" }));
    expect(await screen.findByText("stub-script tl-5")).toBeInTheDocument();
    goTo("/?step=render&job=job-r&timeline=tl-5");
    window.dispatchEvent(new PopStateEvent("popstate"));
    await waitFor(() => expect(screen.getByText("stub-render tl-5 job=job-r")).toBeInTheDocument());
  });

  it("thanh bước: bước chưa tới bị khoá, bấm ① quay về Mô tả", async () => {
    goTo("/?step=ideas");
    render(<CreateVideoView />);
    await screen.findByText(/stub-ideas/);
    expect(screen.getByRole("button", { name: "③ Xem kịch bản" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "① Mô tả" }));
    expect(await screen.findByRole("button", { name: "stub-describe" })).toBeInTheDocument();
    expect(window.location.search).toBe("");
  });

  it("đang ở kịch bản, bấm ② rồi ① trên thanh bước thì hiện đúng bước đó, và vẫn bấm ③ để quay lại được", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue({ render_status: null } as api.TimelineDetail);
    goTo("/?timeline=tl-1&step=script");
    render(<CreateVideoView />);
    await screen.findByText("stub-script tl-1");

    fireEvent.click(screen.getByRole("button", { name: "② Chọn ý tưởng" }));
    expect(await screen.findByText("stub-ideas job=null concept=null")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "② Chọn ý tưởng" })).toHaveAttribute("aria-current", "step");

    fireEvent.click(screen.getByRole("button", { name: "① Mô tả" }));
    expect(await screen.findByRole("button", { name: "stub-describe" })).toBeInTheDocument();
    expect(screen.queryByText(/stub-script/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "③ Xem kịch bản" }));
    expect(await screen.findByText("stub-script tl-1")).toBeInTheDocument();
  });

  it("mở thẳng ?timeline=…&step=ideas (tải lại sau khi bấm ②) vẫn hiện bước ②, không nhảy sang ③ hay ④", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue({ render_status: "approved" } as api.TimelineDetail);
    goTo("/?timeline=tl-1&step=ideas");
    render(<CreateVideoView />);
    expect(await screen.findByText("stub-ideas job=null concept=null")).toBeInTheDocument();
    expect(screen.queryByText(/stub-render/)).not.toBeInTheDocument();
  });

  it("đang ở giữa luồng, bấm menu Tạo video (điều hướng tới \"/\") thì về bước ① Mô tả", async () => {
    goTo("/?step=ideas&job=job-1");
    render(<CreateVideoView />);
    expect(await screen.findByText("stub-ideas job=job-1 concept=null")).toBeInTheDocument();
    // <Link href="/"> / router.push("/") changes the URL without a popstate event.
    act(() => window.history.pushState(null, "", "/"));
    expect(await screen.findByRole("button", { name: "stub-describe" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "① Mô tả" })).toHaveAttribute("aria-current", "step");
  });

  it("②: Thử lại ra job mới thì đường dẫn chuyển sang job mới, giữ kịch bản và ý tưởng đang viết", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue({ render_status: null } as api.TimelineDetail);
    goTo("/?timeline=tl-1&step=ideas&job=job-1&concept=c-1");
    render(<CreateVideoView />);
    await screen.findByText("stub-ideas job=job-1 concept=c-1");
    fireEvent.click(screen.getByRole("button", { name: "retried-job-2" }));
    expect(query()).toEqual({ timeline: "tl-1", step: "ideas", job: "job-2", concept: "c-1" });
    expect(await screen.findByText("stub-ideas job=job-2 concept=c-1")).toBeInTheDocument();
  });

  it("viết kịch bản xong tự mở ③ bằng cách thay mục lịch sử: Back về mục trước đó, không kẹt ở ②", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue({ render_status: null } as api.TimelineDetail);
    goTo("/?step=ideas&job=job-s&concept=c-1");
    render(<CreateVideoView />);
    await screen.findByText("stub-ideas job=job-s concept=c-1");
    const before = window.history.length;
    fireEvent.click(screen.getByRole("button", { name: "auto-open-script" }));
    expect(query()).toEqual({ step: "script", timeline: "tl-5" });
    expect(window.history.length).toBe(before);
    expect(await screen.findByText("stub-script tl-5")).toBeInTheDocument();
  });

  it("qua lại ④ ↔ ③ giữ việc dựng vừa gửi trên đường dẫn, để ④ vẫn theo dõi đúng việc đó; về ② thì bỏ", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue({ render_status: "rendering_review" } as api.TimelineDetail);
    goTo("/?step=render&job=job-r&timeline=tl-5");
    render(<CreateVideoView />);
    await screen.findByText("stub-render tl-5 job=job-r");

    fireEvent.click(screen.getByRole("button", { name: "back" }));
    expect(await screen.findByText("stub-script tl-5")).toBeInTheDocument();
    expect(query()).toEqual({ step: "script", job: "job-r", timeline: "tl-5" });
    fireEvent.click(screen.getByRole("button", { name: "④ Dựng & tải" }));
    expect(await screen.findByText("stub-render tl-5 job=job-r")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "③ Xem kịch bản" }));
    await screen.findByText("stub-script tl-5");
    expect(query()).toEqual({ step: "script", job: "job-r", timeline: "tl-5" });
    fireEvent.click(screen.getByRole("button", { name: "open-render" }));
    expect(await screen.findByText("stub-render tl-5 job=job-r")).toBeInTheDocument();

    // ② watches idea jobs: a render job must never reach it.
    fireEvent.click(screen.getByRole("button", { name: "② Chọn ý tưởng" }));
    expect(await screen.findByText("stub-ideas job=null concept=null")).toBeInTheDocument();
    expect(query()).toEqual({ step: "ideas", timeline: "tl-5" });
  });
});

describe("CreateVideoView: cờ editorV3 chuyển ③ và ④ sang màn Biên tập (U13)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.editorV3 = true;
    vi.mocked(api.getTimelineDetail).mockResolvedValue({ id: "tl-1", render_status: null } as never);
  });
  afterEach(() => {
    flags.editorV3 = false;
    goTo("/");
  });

  it("link vào video không nêu bước: đổi sang /edit, không hỏi trạng thái và không vẽ bước ③", async () => {
    goTo("/?timeline=tl-1");
    render(<CreateVideoView />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/edit?timeline=tl-1"));
    expect(screen.queryByText(/stub-script/)).not.toBeInTheDocument();
    expect(api.getTimelineDetail).not.toHaveBeenCalled();
  });

  it("link có bước rõ ràng ở lại màn cũ", async () => {
    goTo("/?timeline=tl-1&step=script");
    render(<CreateVideoView />);
    expect(await screen.findByText("stub-script tl-1")).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("bước ① và ② không bị đổi", async () => {
    goTo("/?step=ideas&job=job-1");
    render(<CreateVideoView />);
    expect(await screen.findByText(/stub-ideas job=job-1/)).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });
});
