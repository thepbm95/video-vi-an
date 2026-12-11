import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LegacyBuild from "./LegacyBuild";

const push = vi.hoisted(() => vi.fn());
const replace = vi.hoisted(() => vi.fn());
const flags = vi.hoisted(() => ({ editorV3: true, createV3: true, editorBatchRevise: true }));
vi.mock("@/lib/featureFlags", () => ({ featureFlags: flags }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace }) }));
vi.mock("@/features/create/StepScript", () => ({
  default: (p: { timelineId: string; onRenderQueued: (job: { id: string }) => void; onRedoQueued: (c: string, job: { id: string }) => void; onDeleted: () => void; onOpenRender: () => void }) => (
    <div>
      {`stub-script ${p.timelineId}`}
      <button onClick={() => p.onRenderQueued({ id: "job-r" })}>queue-render</button>
      <button onClick={p.onOpenRender}>open-render</button>
      <button onClick={() => p.onRedoQueued("c-1", { id: "job-w" })}>redo</button>
      <button onClick={p.onDeleted}>deleted</button>
    </div>
  ),
}));
vi.mock("@/features/create/StepRender", () => ({
  default: (p: { timelineId: string; renderJobId: string | null; onBackToScript: () => void; onOpenTimeline: (id: string) => void }) => (
    <div>
      {`stub-render ${p.timelineId} job=${p.renderJobId}`}
      <button onClick={p.onBackToScript}>back</button>
      <button onClick={() => p.onOpenTimeline("tl-new")}>open-new</button>
    </div>
  ),
}));

describe("LegacyBuild: Dựng & duyệt trong màn Biên tập", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.createV3 = true;
  });

  it("video chưa có bản dựng: mở bước Xem kịch bản; bấm Dựng video chuyển sang Dựng & tải và theo dõi việc đó", () => {
    render(<LegacyBuild timelineId="tl-1" hasRender={false} />);
    expect(screen.getByText("stub-script tl-1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "queue-render" }));
    expect(screen.getByText("stub-render tl-1 job=job-r")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "back" }));
    expect(screen.getByText("stub-script tl-1")).toBeInTheDocument();
  });

  it("khung ngoài mang tông màn Biên tập: lớp ed-legacy (màu nâu v3 cho màn cũ) và họ chữ font-ed", () => {
    const { container } = render(<LegacyBuild timelineId="tl-1" hasRender />);
    expect(container.firstElementChild).toHaveClass("ed-legacy", "font-ed", "text-ed-text");
    expect(container.firstElementChild).not.toHaveClass("text-slate-100");
  });

  it("video đã có bản dựng: mở thẳng Dựng & tải", () => {
    render(<LegacyBuild timelineId="tl-1" hasRender />);
    expect(screen.getByText("stub-render tl-1 job=null")).toBeInTheDocument();
  });

  it("yêu cầu sửa xong có kịch bản mới: mở kịch bản đó ở màn Biên tập", () => {
    render(<LegacyBuild timelineId="tl-1" hasRender />);
    fireEvent.click(screen.getByRole("button", { name: "open-new" }));
    expect(replace).toHaveBeenCalledWith("/edit?timeline=tl-new");
  });

  it("Báo sai làm lại ý tưởng / xoá kịch bản: đi về màn Tạo video (v3 hoặc cũ theo cờ)", () => {
    const first = render(<LegacyBuild timelineId="tl-1" hasRender={false} />);
    fireEvent.click(screen.getByRole("button", { name: "redo" }));
    expect(push).toHaveBeenLastCalledWith("/?job=job-w&mode=write&concept=c-1");
    fireEvent.click(screen.getByRole("button", { name: "deleted" }));
    expect(push).toHaveBeenLastCalledWith("/");
    first.unmount();
    flags.createV3 = false;
    render(<LegacyBuild timelineId="tl-1" hasRender={false} />);
    fireEvent.click(screen.getByRole("button", { name: "redo" }));
    expect(push).toHaveBeenLastCalledWith("/?step=ideas&job=job-w&concept=c-1");
    fireEvent.click(screen.getByRole("button", { name: "deleted" }));
    expect(push).toHaveBeenLastCalledWith("/?step=ideas");
  });
});
