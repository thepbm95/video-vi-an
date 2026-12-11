import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import EditWorkspace from "./EditWorkspace";
import { NO_REVIEW, type ReviewInfo } from "./ai/aiModel";
import { asTimelineDetail, makeEditorTimeline, makeEditorTimelineWithSourceText, transitionRulesFixture } from "./editorFixtures";

const open = (detail = makeEditorTimeline()) =>
  render(<EditWorkspace detail={asTimelineDetail(detail)} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} />);

const cards = () => screen.getAllByRole("button", { name: /^Cảnh \d+, / });

describe("EditWorkspace: bước hướng dẫn theo bản dựng thật (U-state)", () => {
  // Thẻ hướng dẫn lần đầu đã xem (đóng): nút trên thanh hiện "Hướng dẫn · bước n/3" (thẻ đang mở thì nút là "Ẩn hướng dẫn").
  const withReview = (over: Partial<ReviewInfo>) => {
    window.localStorage.setItem("vian.editor.guide.seen", "1");
    return render(<EditWorkspace detail={asTimelineDetail(makeEditorTimeline())} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} review={{ ...NO_REVIEW, ...over }} />);
  };
  const step = () => screen.getByRole("button", { name: /hướng dẫn/i, expanded: false });

  it("chưa có bản dựng: Bước 1/3", () => {
    withReview({});
    expect(step()).toHaveTextContent("bước 1/3");
  });

  it("có bản dựng xem được (cảnh chưa xem): Bước 3/3, đúng trạng thái thật", () => {
    withReview({ hasRender: true, videoUrl: "/api/media/r-1-review" });
    expect(step()).toHaveTextContent("bước 3/3");
  });

  it("bản dựng mới nhất lỗi: vẫn Bước 1/3, không nhảy sang bước chốt duyệt", () => {
    withReview({ hasRender: true, videoUrl: "/api/media/r-1-review", failure: "Máy chưa dựng được video này." });
    expect(step()).toHaveTextContent("bước 1/3");
  });
});

describe("EditWorkspace: khung, dải cảnh và (các bước sau) panel", () => {
  it("dải cảnh nằm dưới thân màn, trong khung full-màn", () => {
    const { container } = open();
    expect(container.firstElementChild).toHaveClass("h-screen", "overflow-hidden");
    expect(within(screen.getByRole("region", { name: "Các cảnh" })).getAllByRole("listitem")).toHaveLength(4);
    expect(cards()).toHaveLength(4);
  });

  it("hình thoi chuyển cảnh chỉ hiện khi đổi sang chế độ Đầy đủ", () => {
    open();
    expect(screen.queryAllByTestId("transition-diamond")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    expect(screen.getAllByTestId("transition-diamond")).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Đơn giản" }));
    expect(screen.queryAllByTestId("transition-diamond")).toHaveLength(0);
  });

  it("cảnh có chữ gốc được báo bằng dấu ! và tính vào 'Chỉ hiện cảnh cần xem'", () => {
    open(makeEditorTimelineWithSourceText());
    expect(screen.getAllByTestId("flag-badge")).toHaveLength(1);
    expect(screen.getByRole("checkbox", { name: "Chỉ hiện cảnh cần xem (1)" })).toBeInTheDocument();
    expect(cards()[1]).toHaveAccessibleName("Cảnh 2, Chưa xem, có điểm AI lưu ý");
  });

  it("kịch bản không có chữ gốc thì không có cảnh nào bị báo", () => {
    open();
    expect(screen.queryAllByTestId("flag-badge")).toHaveLength(0);
    expect(screen.getByRole("checkbox", { name: "Chỉ hiện cảnh cần xem (0)" })).toBeInTheDocument();
  });

  it("bấm + mở chỗ thêm cảnh ở cột phải, chọn thẻ khác thì đóng", () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh vào giữa cảnh 2 và 3" }));
    expect(screen.getByRole("heading", { level: 2, name: "Thêm cảnh vào giữa cảnh 2 và 3" })).toBeInTheDocument();
    fireEvent.click(cards()[2]);
    expect(screen.queryByRole("heading", { level: 2, name: "Thêm cảnh vào giữa cảnh 2 và 3" })).not.toBeInTheDocument();
  });

  it("cột phải là panel cảnh đang chọn; chọn thẻ trên dải thì panel đổi theo", () => {
    open();
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 1 / 4" })).toBeInTheDocument();
    fireEvent.click(cards()[2]);
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 3 / 4" })).toBeInTheDocument();
    expect(screen.getByTestId("scene-meta")).toHaveTextContent("Món ăn 2 · 3,0 giây · Chưa xem");
  });

  it("phím ← → đổi cảnh đang chọn ở cả panel lẫn dải", () => {
    open();
    fireEvent.keyDown(document.body, { key: "ArrowRight" });
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 2 / 4" })).toBeInTheDocument();
    expect(cards()[1]).toHaveAttribute("aria-pressed", "true");
    fireEvent.keyDown(document.body, { key: "ArrowLeft" });
    expect(cards()[0]).toHaveAttribute("aria-pressed", "true");
  });

  it("footer đếm góp ý đang chờ: đổi quyết định là đổi số, kèm câu tóm tắt", () => {
    open();
    const footer = screen.getByRole("status", { name: "Góp ý đang chờ" });
    expect(footer).toHaveTextContent("0 góp ý đang chờ");
    fireEvent.click(screen.getByRole("button", { name: "Đổi cảnh" }));
    expect(footer).toHaveTextContent("1 góp ý đang chờ");
    expect(footer).toHaveTextContent("1 cảnh cần đổi hoặc bỏ");
    fireEvent.change(screen.getByLabelText("Vì sao? (AI sẽ đọc để chọn lại)"), { target: { value: "Tay che mất món" } });
    expect(footer).toHaveTextContent("2 góp ý đang chờ");
    expect(footer).toHaveTextContent("1 cảnh cần đổi hoặc bỏ, 1 góp ý cho cảnh");
    fireEvent.click(screen.getByRole("button", { name: "Đổi cảnh" }));
    expect(footer).toHaveTextContent("1 góp ý đang chờ");
  });

  it("Cảnh hợp không phải góp ý; đổi quyết định ở dải cũng đổi chấm màu", () => {
    open();
    const footer = screen.getByRole("status", { name: "Góp ý đang chờ" });
    fireEvent.click(screen.getByRole("button", { name: "Cảnh hợp" }));
    expect(footer).toHaveTextContent("0 góp ý đang chờ");
    expect(cards()[0]).toHaveAccessibleName("Cảnh 1, Hợp");
    fireEvent.click(screen.getByRole("button", { name: "Bỏ cảnh" }));
    expect(footer).toHaveTextContent("1 góp ý đang chờ");
    expect(cards()[0]).toHaveAccessibleName("Cảnh 1, Bỏ");
  });

  it("'Duyệt hết cảnh còn lại' không tạo góp ý mới", () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: /^Duyệt hết cảnh còn lại/ }));
    expect(screen.getByRole("status", { name: "Góp ý đang chờ" })).toHaveTextContent("0 góp ý đang chờ");
    expect(screen.getByRole("button", { name: "Cảnh hợp" })).toHaveAttribute("aria-pressed", "true");
  });

  it("cảnh có chữ gốc: thẻ AI lưu ý ở panel, bấm Đổi cảnh thì footer đếm và dải đổi chấm", () => {
    open(makeEditorTimelineWithSourceText());
    fireEvent.click(cards()[1]);
    const notice = screen.getByRole("note");
    expect(notice).toHaveTextContent("AI lưu ý · lúc 0:03");
    fireEvent.click(within(notice).getByRole("button", { name: "Đổi cảnh này vì có chữ gốc" }));
    expect(screen.getByRole("status", { name: "Góp ý đang chờ" })).toHaveTextContent("1 góp ý đang chờ");
    expect(cards()[1]).toHaveAccessibleName("Cảnh 2, Cần đổi, có điểm AI lưu ý");
  });

  it("sân khấu 9:16 rỗng: nền gần đen, bo 14px, bóng đổ như v3", () => {
    const bare = makeEditorTimeline();
    bare.lineage = { ...bare.lineage, clips: bare.lineage.clips.map((clip) => ({ ...clip, scene: clip.scene ? { ...clip.scene, keyframe_urls: [] } : clip.scene })) };
    open(bare);
    // Chữ nằm trong một span có đệm ngang; khung 9:16 là thẻ cha (không đệm ngang để ảnh phủ kín, không có vạch đen hai bên: U-polish mục 17).
    const stage = screen.getByText("Khung xem video sẽ hiện ở đây.").parentElement as HTMLElement;
    expect(stage).not.toHaveClass("px-6");
    expect(stage).toHaveClass("aspect-[9/16]", "bg-[#0F0C0A]", "rounded-[14px]", "border-ed-line", "shadow-[0_12px_40px_rgba(0,0,0,0.45)]");
    expect(stage).not.toHaveClass("bg-ed-sub");
    // U0fix (Neon): chữ trống sân khấu ed-faint, 13px (U-polish: ed-faint nâng lên #A89C90 cho đủ tương phản).
    expect(stage).toHaveClass("text-ed-faint", "text-[13px]");
    expect(stage).not.toHaveClass("text-ed-muted", "text-xs");
  });

  it("panel cảnh nằm thẳng trong thẻ cột phải, không lồng thêm một thẻ", () => {
    open();
    const right = screen.getByRole("complementary", { name: "Cột phải" });
    const panel = within(right).getByRole("heading", { level: 2, name: "Cảnh 1 / 4" }).closest("section") as HTMLElement;
    expect(panel).not.toHaveClass("bg-ed-panel");
    expect(panel).not.toHaveClass("border");
  });

  it("không có chữ kỹ thuật ở cả hai chế độ", () => {
    const { container } = open(makeEditorTimelineWithSourceText());
    expectNoBannedWords(container);
    fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
    expectNoBannedWords(container);
  });
});
