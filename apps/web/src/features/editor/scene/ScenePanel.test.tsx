import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import { makeEditorTimeline, makeEditorTimelineWithSourceText, transitionRulesFixture } from "../editorFixtures";
import type { EditorTimelineDetail } from "../editorFixtures.types";
import { hasSourceText } from "../sourceText";
import { useTimelineEditor } from "../useTimelineEditor";
import ScenePanel from "./ScenePanel";

function Harness({ detail }: { detail?: EditorTimelineDetail }) {
  const timeline = detail ?? makeEditorTimeline();
  const editor = useTimelineEditor(timeline, { rules: transitionRulesFixture, flagged: [] });
  const clip = timeline.lineage.clips[editor.selected];
  return (
    <>
      <ScenePanel editor={editor} sourceText={clip ? hasSourceText(clip) : false} />
      {/* Chỉ để thử: nằm trong data-advanced nên không tính vào chữ người dùng thấy. */}
      <div data-advanced>
        <output data-testid="pending">{editor.pending.total}</output>
        <output data-testid="batch">{JSON.stringify(editor.batch().scene_reviews)}</output>
      </div>
    </>
  );
}

const verdict = (name: string) => within(screen.getByRole("group", { name: "Quyết định cho cảnh này" })).getByRole("button", { name });
const reasons = () => screen.queryByRole("group", { name: "Lý do nhanh" });
const batch = () => JSON.parse(screen.getByTestId("batch").textContent ?? "[]");

describe("ScenePanel: quyết định từng cảnh", () => {
  it("hiện số thứ tự cảnh, phần, thời lượng và tình trạng", () => {
    render(<Harness />);
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 1 / 4" })).toBeInTheDocument();
    expect(screen.getByTestId("scene-meta")).toHaveTextContent("Mở đầu · 3,0 giây · Chưa xem");
  });

  it("chữ tình trạng đổi màu theo quyết định: Chưa xem, Hợp, Cần đổi (U23-fix)", () => {
    render(<Harness />);
    const status = () => screen.getByTestId("scene-status");
    expect(status()).toHaveClass("text-ed-accent"); // #DDC5A5
    fireEvent.click(verdict("Cảnh hợp"));
    expect(status()).toHaveClass("text-ed-ok"); // #6BBF73
    fireEvent.click(verdict("Đổi cảnh"));
    expect(status()).toHaveTextContent("Cần đổi");
    expect(status()).toHaveClass("text-ed-warn"); // #E0A84F
    fireEvent.click(verdict("Bỏ cảnh"));
    expect(status()).toHaveClass("text-ed-bad"); // #D9774A
  });

  it("nút chưa chọn chữ #BFB3A6 viền nhạt 0,16; chip lý do cao 32px (U23-fix)", () => {
    render(<Harness />);
    expect(verdict("Cảnh hợp")).toHaveClass("text-ed-muted", "border-[rgba(221,197,165,0.16)]");
    fireEvent.click(verdict("Cảnh hợp"));
    expect(verdict("Cảnh hợp")).not.toHaveClass("text-ed-muted");
    fireEvent.click(verdict("Bỏ cảnh"));
    for (const chip of within(reasons()!).getAllByRole("button")) expect(chip).toHaveClass("min-h-8");
  });

  it("có ba nút Cảnh hợp, Đổi cảnh, Bỏ cảnh, bấm là chọn, bấm lại là về chưa xem", () => {
    render(<Harness />);
    for (const name of ["Cảnh hợp", "Đổi cảnh", "Bỏ cảnh"]) expect(verdict(name)).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(verdict("Cảnh hợp"));
    expect(verdict("Cảnh hợp")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("scene-meta")).toHaveTextContent("Mở đầu · 3,0 giây · Hợp");
    fireEvent.click(verdict("Đổi cảnh"));
    expect(verdict("Cảnh hợp")).toHaveAttribute("aria-pressed", "false");
    expect(verdict("Đổi cảnh")).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(verdict("Đổi cảnh"));
    expect(verdict("Đổi cảnh")).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByTestId("scene-meta")).toHaveTextContent("Mở đầu · 3,0 giây · Chưa xem");
  });

  it("chip lý do chỉ hiện khi chọn Đổi cảnh hoặc Bỏ cảnh, đủ 8 lý do", () => {
    render(<Harness />);
    expect(reasons()).not.toBeInTheDocument();
    fireEvent.click(verdict("Cảnh hợp"));
    expect(reasons()).not.toBeInTheDocument();
    fireEvent.click(verdict("Bỏ cảnh"));
    const labels = within(reasons()!)
      .getAllByRole("button")
      .map((chip) => chip.textContent);
    expect(labels).toEqual([
      "Sai món",
      "Hình mờ, rung",
      "Trùng cảnh khác",
      "Có chữ gốc",
      "Không rõ món",
      "Không hợp nhịp",
      "Góc quay lệch",
      "Lý do khác",
    ]);
  });

  it("chip lý do chọn được nhiều cái, có aria-pressed, và về trống khi đổi sang Cảnh hợp", () => {
    render(<Harness />);
    fireEvent.click(verdict("Đổi cảnh"));
    const chip = (name: string) => within(reasons()!).getByRole("button", { name });
    fireEvent.click(chip("Sai món"));
    fireEvent.click(chip("Hình mờ, rung"));
    expect(chip("Sai món")).toHaveAttribute("aria-pressed", "true");
    expect(chip("Hình mờ, rung")).toHaveAttribute("aria-pressed", "true");
    expect(chip("Trùng cảnh khác")).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(chip("Sai món"));
    expect(chip("Sai món")).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(verdict("Cảnh hợp"));
    fireEvent.click(verdict("Đổi cảnh"));
    expect(chip("Hình mờ, rung")).toHaveAttribute("aria-pressed", "false");
  });

  it("ô 'Vì sao?' ghi chú cho cảnh và đi vào nội dung gửi cùng quyết định và lý do", () => {
    render(<Harness />);
    fireEvent.click(verdict("Đổi cảnh"));
    fireEvent.click(within(reasons()!).getByRole("button", { name: "Sai món" }));
    fireEvent.change(screen.getByLabelText("Vì sao? (AI sẽ đọc để chọn lại)"), { target: { value: "Tay che mất món" } });
    expect(batch()).toEqual([{ clip_index: 0, verdict: "doi", reason_codes: ["sai_mon"], note: "Tay che mất món" }]);
  });

  it("đổi quyết định đổi bộ đếm chờ gửi; về chưa xem thì về 0", () => {
    render(<Harness />);
    expect(screen.getByTestId("pending")).toHaveTextContent("0");
    fireEvent.click(verdict("Bỏ cảnh"));
    expect(screen.getByTestId("pending")).toHaveTextContent("1");
    fireEvent.click(verdict("Bỏ cảnh"));
    expect(screen.getByTestId("pending")).toHaveTextContent("0");
  });

  it("lời nhắn theo quyết định: đổi thì AI chọn cảnh khác, bỏ thì cắt khỏi video", () => {
    render(<Harness />);
    expect(screen.queryByText("AI sẽ chọn cảnh khác khi bạn gửi góp ý.")).not.toBeInTheDocument();
    fireEvent.click(verdict("Đổi cảnh"));
    expect(screen.getByText("AI sẽ chọn cảnh khác khi bạn gửi góp ý.")).toBeInTheDocument();
    fireEvent.click(verdict("Bỏ cảnh"));
    expect(screen.queryByText("AI sẽ chọn cảnh khác khi bạn gửi góp ý.")).not.toBeInTheDocument();
    expect(screen.getByText("Cảnh này sẽ bị bỏ khỏi video khi bạn gửi góp ý.")).toBeInTheDocument();
  });

  it("nút ‹ › chuyển cảnh trước/sau và khoá ở hai đầu", () => {
    render(<Harness />);
    const previous = screen.getByRole("button", { name: "Cảnh trước" });
    const next = screen.getByRole("button", { name: "Cảnh sau" });
    expect(previous).toBeDisabled();
    fireEvent.click(next);
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 2 / 4" })).toBeInTheDocument();
    expect(previous).toBeEnabled();
    fireEvent.click(next);
    fireEvent.click(next);
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 4 / 4" })).toBeInTheDocument();
    expect(next).toBeDisabled();
    fireEvent.click(previous);
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 3 / 4" })).toBeInTheDocument();
  });

  it("quyết định giữ nguyên khi đi qua lại giữa các cảnh", () => {
    render(<Harness />);
    fireEvent.click(verdict("Cảnh hợp"));
    fireEvent.click(screen.getByRole("button", { name: "Cảnh sau" }));
    expect(verdict("Cảnh hợp")).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(screen.getByRole("button", { name: "Cảnh trước" }));
    expect(verdict("Cảnh hợp")).toHaveAttribute("aria-pressed", "true");
  });

  it("phím ← → chuyển cảnh, nhưng không khi đang gõ chữ hoặc giữ phím điều khiển", () => {
    render(<Harness />);
    const title = (n: number) => screen.getByRole("heading", { level: 2, name: `Cảnh ${n} / 4` });
    fireEvent.keyDown(document.body, { key: "ArrowRight" });
    expect(title(2)).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "ArrowRight" });
    expect(title(3)).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "ArrowLeft" });
    expect(title(2)).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "ArrowRight", ctrlKey: true });
    expect(title(2)).toBeInTheDocument();
    fireEvent.keyDown(screen.getByLabelText("Vì sao? (AI sẽ đọc để chọn lại)"), { key: "ArrowRight" });
    expect(title(2)).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "ArrowLeft" });
    fireEvent.keyDown(document.body, { key: "ArrowLeft" });
    expect(title(1)).toBeInTheDocument();
  });

  it("dấu ? giải thích phần cảnh này", () => {
    render(<Harness />);
    const help = screen.getByRole("button", { name: "Giải thích phần cảnh này" });
    fireEvent.click(help);
    expect(help).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("note")).toHaveTextContent(/Xem từng cảnh rồi chọn Hợp, Đổi hoặc Bỏ/);
  });

  it("không có thẻ 'AI lưu ý' khi clip gốc không có chữ", () => {
    render(<Harness />);
    expect(screen.queryByText(/AI lưu ý/)).not.toBeInTheDocument();
  });

  it("clip gốc có chữ: thẻ 'AI lưu ý' nêu mốc giờ, nút Đổi cảnh chọn đổi và ghi lý do 'Có chữ gốc'", () => {
    render(<Harness detail={makeEditorTimelineWithSourceText()} />);
    fireEvent.click(screen.getByRole("button", { name: "Cảnh sau" }));
    const note = screen.getByRole("note");
    expect(note).toHaveTextContent("AI lưu ý · lúc 0:03");
    expect(note).toHaveTextContent("Trong clip gốc có sẵn chữ, chữ mới dễ bị đè lên.");
    fireEvent.click(within(note).getByRole("button", { name: "Đổi cảnh này vì có chữ gốc" }));
    expect(verdict("Đổi cảnh")).toHaveAttribute("aria-pressed", "true");
    expect(within(reasons()!).getByRole("button", { name: "Có chữ gốc" })).toHaveAttribute("aria-pressed", "true");
    expect(batch()).toEqual([{ clip_index: 1, verdict: "doi", reason_codes: ["co_chu_goc"], note: null }]);
    expect(within(screen.getByRole("note")).queryByRole("button")).not.toBeInTheDocument();
  });

  it("thẻ 'AI lưu ý' chỉ hiện ở cảnh có chữ gốc", () => {
    render(<Harness detail={makeEditorTimelineWithSourceText()} />);
    expect(screen.queryByText(/AI lưu ý/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cảnh sau" }));
    expect(screen.getByText(/AI lưu ý/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cảnh sau" }));
    expect(screen.queryByText(/AI lưu ý/)).not.toBeInTheDocument();
  });

  it("kịch bản không có cảnh thì báo rõ, không có nút quyết định", () => {
    const empty = makeEditorTimeline();
    empty.data.tracks.video = [];
    empty.lineage = { ...empty.lineage, clips: [] };
    render(<Harness detail={empty} />);
    expect(screen.getByText("Chưa có cảnh nào để xem.")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Quyết định cho cảnh này" })).not.toBeInTheDocument();
  });

  it("không có chữ kỹ thuật, kể cả khi mở ?, chọn Đổi cảnh và có thẻ AI lưu ý", () => {
    const { container } = render(<Harness detail={makeEditorTimelineWithSourceText()} />);
    fireEvent.click(screen.getByRole("button", { name: "Cảnh sau" }));
    fireEvent.click(screen.getByRole("button", { name: "Giải thích phần cảnh này" }));
    fireEvent.click(verdict("Đổi cảnh"));
    expectNoBannedWords(container);
    fireEvent.click(verdict("Bỏ cảnh"));
    expectNoBannedWords(container);
  });
});
