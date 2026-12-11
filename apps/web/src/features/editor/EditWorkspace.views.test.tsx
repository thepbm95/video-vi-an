import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cutPicture } from "@/features/create/timelinePlan";
import { expectNoBannedWords } from "@/test/visibleText";
import EditWorkspace from "./EditWorkspace";
import type { ReviewInfo } from "./ai/aiModel";
import { asTimelineDetail, makeEditorTimeline, transitionRulesFixture } from "./editorFixtures";

const flags = vi.hoisted(() => ({ editorV3: true, createV3: true, editorBatchRevise: true, editorBuildV3: true }));
vi.mock("@/lib/featureFlags", () => ({ featureFlags: flags }));
vi.mock("./build/BuildReview", () => ({
  default: (p: { detail: { id: string }; onOpenView: (view: string) => void }) => (
    <div>
      {`stub-new-build ${p.detail.id}`}
      <button onClick={() => p.onOpenView("canh")}>stub-back</button>
    </div>
  ),
}));
vi.mock("./LegacyBuild", () => ({
  default: (p: { timelineId: string; hasRender: boolean }) => <div>{`stub-build ${p.timelineId} render=${String(p.hasRender)}`}</div>,
}));

if (typeof window.PointerEvent === "undefined") {
  (window as unknown as { PointerEvent: unknown }).PointerEvent = class extends MouseEvent {};
}

const review = (over: Partial<ReviewInfo> = {}): ReviewInfo => ({
  hasRender: true,
  videoUrl: "/api/reviews/r-1/video",
  points: [],
  items: [],
  summary: null,
  failure: null,
  ...over,
});

const open = (props: Partial<React.ComponentProps<typeof EditWorkspace>> = {}, detail = makeEditorTimeline()) =>
  render(
    <EditWorkspace
      detail={asTimelineDetail(detail)}
      title="Video thử"
      statusLabel="Chưa dựng"
      rules={transitionRulesFixture}
      batchRevise
      {...props}
    />
  );

const views = () => within(screen.getByRole("group", { name: "Màn biên tập" }));
const goto = (name: string) => fireEvent.click(views().getByRole("button", { name }));
const cards = () => screen.getAllByRole("button", { name: /^Cảnh \d+, / });
const sceneHeading = (n: number) => screen.getByRole("heading", { level: 2, name: `Cảnh ${n} / 4` });

describe("EditWorkspace: năm màn con (U13)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.editorBuildV3 = true;
  });

  it("thanh trên có đủ năm màn con, mặc định Chỉnh cảnh (panel cảnh + dải cảnh)", () => {
    const { container } = open();
    expect(["Chỉnh cảnh", "Lời & chữ", "Xem & góp ý", "AI báo", "Dựng & duyệt"].map((name) => views().getByRole("button", { name }))).toHaveLength(5);
    expect(views().getByRole("button", { name: "Chỉnh cảnh" })).toHaveAttribute("aria-pressed", "true");
    expect(sceneHeading(1)).toBeInTheDocument();
    expect(screen.queryByRole("main", { name: "Nội dung màn con" })).not.toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("sân khấu của Chỉnh cảnh hiện ảnh của cảnh đang chọn, đổi theo cảnh", () => {
    const detail = makeEditorTimeline();
    const picture = (at: number) => cutPicture(detail.lineage.clips[at].scene, detail.lineage.clips[at].source_in_ms, detail.lineage.clips[at].source_out_ms);
    open({}, detail);
    expect(screen.getByRole("img", { name: "Cảnh 1" })).toHaveAttribute("src", picture(0) as string);
    fireEvent.click(cards()[2]);
    expect(screen.getByRole("img", { name: "Cảnh 3" })).toHaveAttribute("src", picture(2) as string);
    expect(screen.queryByRole("img", { name: "Cảnh 1" })).not.toBeInTheDocument();
  });

  it("ảnh cảnh không tải được: về khung trống, không để ảnh vỡ", () => {
    open();
    fireEvent.error(screen.getByRole("img", { name: "Cảnh 1" }));
    expect(screen.queryByRole("img", { name: "Cảnh 1" })).not.toBeInTheDocument();
    expect(screen.getByText("Khung xem video sẽ hiện ở đây.")).toBeInTheDocument();
  });

  it("initialView mở thẳng một màn con (AI báo, Dựng & duyệt cũ khi cờ màn mới tắt)", () => {
    flags.editorBuildV3 = false;
    const first = open({ initialView: "ai-bao", review: review() });
    expect(views().getByRole("button", { name: "AI báo" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("heading", { level: 2, name: "AI báo" })).toBeInTheDocument();
    first.unmount();
    open({ initialView: "dung" });
    expect(screen.getByText(/stub-build .* render=false/)).toBeInTheDocument();
  });

  it("Dựng & duyệt: biết video đã có bản dựng chưa (theo trạng thái của kịch bản; màn cũ sau cờ)", () => {
    flags.editorBuildV3 = false;
    open({ initialView: "dung" }, makeEditorTimeline({ render_status: "awaiting_human_review" }));
    expect(screen.getByText(/render=true/)).toBeInTheDocument();
  });

  it("dải cảnh và chân màn vẫn còn ở mọi màn con (màn Dựng & duyệt cũ)", () => {
    flags.editorBuildV3 = false;
    open();
    for (const name of ["Lời & chữ", "Xem & góp ý", "AI báo", "Dựng & duyệt", "Chỉnh cảnh"]) {
      goto(name);
      expect(screen.getByRole("region", { name: "Các cảnh" })).toBeInTheDocument();
      expect(screen.getByRole("status", { name: "Góp ý đang chờ" })).toBeInTheDocument();
    }
  });

  it("Dựng & duyệt mới (cờ BẬT) thay dải cảnh và chân màn bằng màn riêng; các màn con khác vẫn có dải cảnh", () => {
    open();
    for (const name of ["Lời & chữ", "Xem & góp ý", "AI báo"]) {
      goto(name);
      expect(screen.getByRole("region", { name: "Các cảnh" })).toBeInTheDocument();
    }
    goto("Dựng & duyệt");
    expect(screen.getByText("stub-new-build " + makeEditorTimeline().id)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Các cảnh" })).not.toBeInTheDocument();
    expect(screen.queryByRole("status", { name: "Góp ý đang chờ" })).not.toBeInTheDocument();
    expect(screen.getByRole("main", { name: "Nội dung màn con" })).toHaveClass("overflow-hidden");
    fireEvent.click(screen.getByRole("button", { name: "stub-back" }));
    expect(views().getByRole("button", { name: "Chỉnh cảnh" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("region", { name: "Các cảnh" })).toBeInTheDocument();
  });
});

describe("EditWorkspace: Lời & chữ nối với cảnh đang chọn", () => {
  it("tab chữ chỉ hiện chữ của cảnh đang chọn; chữ khác mờ; bấm chữ mờ nhảy sang cảnh có chữ đó", () => {
    open();
    fireEvent.click(cards()[3]);
    goto("Lời & chữ");
    const list = screen.getByRole("list", { name: "Chữ trên video" });
    const rows = within(list).getAllByRole("button");
    expect(rows.map((row) => row.getAttribute("data-dimmed"))).toEqual(["true", "true", null]);
    fireEvent.click(rows[1]);
    goto("Chỉnh cảnh");
    expect(sceneHeading(2)).toBeInTheDocument();
  });

  it("sửa chữ chưa lưu: sang màn khác rồi quay lại vẫn còn (không mất chữ đang sửa)", () => {
    open();
    goto("Lời & chữ");
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    expect(screen.getByText("Có chữ đã sửa, chưa lưu lên video.")).toBeInTheDocument();
    goto("AI báo");
    // Màn khác đang hiện; chữ đang sửa chỉ bị ẩn, không bị dỡ.
    expect(screen.getByText("Có chữ đã sửa, chưa lưu lên video.").closest("[hidden]")).not.toBeNull();
    goto("Lời & chữ");
    expect(screen.getByText("Có chữ đã sửa, chưa lưu lên video.").closest("[hidden]")).toBeNull();
  });

  it("video đã duyệt: không thêm chữ được", () => {
    open({}, makeEditorTimeline({ render_status: "approved" }));
    goto("Lời & chữ");
    expect(screen.getByRole("button", { name: "Thêm chữ" })).toBeDisabled();
  });
});

describe("EditWorkspace: Xem & góp ý và AI báo", () => {
  it("Xem & góp ý dùng video của bản dựng; ghi chú theo mốc tính vào bộ đếm góp ý ở chân màn", () => {
    open({ review: review() });
    goto("Xem & góp ý");
    expect(screen.getByTestId("review-video")).toHaveAttribute("src", "/api/reviews/r-1/video");
    expect(screen.getByRole("status", { name: "Góp ý đang chờ" })).toHaveTextContent("0 góp ý đang chờ");
  });

  it("chưa có bản dựng: Xem & góp ý nói chưa có, không bịa video", () => {
    open();
    goto("Xem & góp ý");
    expect(screen.getByText("Chưa có bản dựng thử để xem.")).toBeInTheDocument();
    expect(screen.queryByTestId("review-video")).not.toBeInTheDocument();
  });

  it("điểm AI có giờ làm cảnh đó thành cảnh 'AI báo' trên dải cảnh", () => {
    open({ review: review({ points: [{ text: "Chữ trên hình bị tràn khung", serious: true, atMs: 7000 }] }) });
    expect(cards()[2]).toHaveAccessibleName("Cảnh 3, Chưa xem, có điểm AI lưu ý");
    expect(screen.getByRole("checkbox", { name: "Chỉ hiện cảnh cần xem (1)" })).toBeInTheDocument();
  });

  it("AI báo: Mở cảnh đưa về Chỉnh cảnh đúng cảnh; Xem đoạn này mở Xem & góp ý ở đúng mốc", () => {
    const points = [{ text: "Chữ trên hình bị tràn khung", serious: true, atMs: 7000 }];
    open({ initialView: "ai-bao", review: review({ points, items: [{ text: "Chữ trên hình bị tràn khung (lúc 00:07)", serious: true }] }) });
    fireEvent.click(screen.getByRole("button", { name: "Xem đoạn này" }));
    expect(views().getByRole("button", { name: "Xem & góp ý" })).toHaveAttribute("aria-pressed", "true");
    const video = screen.getByTestId("review-video") as HTMLVideoElement;
    Object.defineProperty(video, "duration", { configurable: true, value: 12 });
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(7);
    goto("AI báo");
    fireEvent.click(screen.getByRole("button", { name: "Mở cảnh 3" }));
    expect(views().getByRole("button", { name: "Chỉnh cảnh" })).toHaveAttribute("aria-pressed", "true");
    expect(sceneHeading(3)).toBeInTheDocument();
  });

  it("AI báo: cảnh có chữ gốc được liệt kê", () => {
    const detail = makeEditorTimeline();
    detail.lineage.clips[1] = { ...detail.lineage.clips[1], scene: { ...detail.lineage.clips[1].scene!, has_source_text: true } };
    open({ initialView: "ai-bao" }, detail);
    expect(screen.getByRole("list", { name: "Cảnh có chữ sẵn trong clip gốc" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mở cảnh 2" }));
    expect(sceneHeading(2)).toBeInTheDocument();
  });
});
