import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import { makeEditorTimeline, transitionRulesFixture } from "../editorFixtures";
import type { EditorTimelineDetail } from "../editorFixtures.types";
import { useTimelineEditor } from "../useTimelineEditor";
import SceneStrip2 from "./SceneStrip2";

interface HarnessProps {
  detail?: EditorTimelineDetail;
  flagged?: number[];
  full?: boolean;
  onAddScene?: (afterIndex: number) => void;
  withTransitionButton?: boolean;
}

function Harness({ detail, flagged = [1], full = false, onAddScene, withTransitionButton = false }: HarnessProps) {
  const timeline = detail ?? makeEditorTimeline();
  const editor = useTimelineEditor(timeline, { flagged, rules: transitionRulesFixture });
  return (
    <SceneStrip2
      editor={editor}
      pictures={timeline.lineage.clips.map((clip) => clip.scene?.keyframe_urls?.[0] ?? null)}
      full={full}
      onAddScene={onAddScene}
      onOpenTransition={withTransitionButton ? (index) => editor.actions.setTransition(index, "cut") : undefined}
    />
  );
}

const cards = () => screen.getAllByRole("button", { name: /^Cảnh \d+, / });
const partGroup = () => screen.getByRole("group", { name: "Các phần" });
const partButton = (name: RegExp) => within(partGroup()).getByRole("button", { name });

describe("SceneStrip2: ảnh đại diện lỗi (U-polish mục 26)", () => {
  it("ảnh không tải được thì thay bằng khung chờ có biểu tượng khung hình, không để ảnh rách của trình duyệt", () => {
    const { container } = render(<Harness />);
    const img = container.querySelector("li img") as HTMLImageElement;
    expect(img).not.toBeNull();
    const before = container.querySelectorAll("li img").length;
    fireEvent.error(img);
    expect(container.querySelectorAll("li img").length).toBe(before - 1);
    expect(screen.getAllByTestId("thumb-placeholder")).toHaveLength(1);
  });
});

describe("SceneStrip2: dải cảnh của màn biên tập", () => {
  it("hiện đủ thẻ cảnh, tổng số cảnh và tổng thời lượng", () => {
    render(<Harness />);
    expect(cards()).toHaveLength(4);
    expect(screen.getByText("4 cảnh · 0:12")).toBeInTheDocument();
    expect(cards()[0]).toHaveAccessibleName("Cảnh 1, Chưa xem");
    expect(cards()[1]).toHaveAccessibleName("Cảnh 2, Chưa xem, có điểm AI lưu ý");
  });

  it("thẻ đang chọn có aria-pressed và đổi theo cú bấm", () => {
    render(<Harness />);
    expect(cards()[0]).toHaveAttribute("aria-pressed", "true");
    expect(cards()[2]).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(cards()[2]);
    expect(cards()[2]).toHaveAttribute("aria-pressed", "true");
    expect(cards()[0]).toHaveAttribute("aria-pressed", "false");
  });

  it("có nhóm lọc phần: Tất cả mặc định, mỗi phần kèm số cảnh cần xem", () => {
    render(<Harness />);
    const names = within(partGroup())
      .getAllByRole("button")
      .map((button) => button.getAttribute("aria-label"));
    expect(names).toEqual([
      "Tất cả, 1 cảnh cần xem",
      "Mở đầu, không có cảnh cần xem",
      "Món ăn, 1 cảnh cần xem",
      "Món ăn 2, không có cảnh cần xem",
      "Kêu gọi, không có cảnh cần xem",
    ]);
    expect(partButton(/^Tất cả/)).toHaveAttribute("aria-pressed", "true");
  });

  it("huy hiệu các phần cộng lại đúng bằng số ở ô lọc, ở mọi trạng thái", () => {
    render(<Harness flagged={[0, 1, 2]} />);
    const filterCount = () =>
      Number(screen.getByRole("checkbox", { name: /^Chỉ hiện cảnh cần xem \(\d+\)$/ }).closest("label")?.textContent?.match(/\((\d+)\)/)?.[1]);
    const badgeSum = () =>
      within(partGroup())
        .getAllByRole("button")
        .slice(1)
        .reduce((sum, button) => sum + Number(button.getAttribute("aria-label")?.match(/, (\d+) cảnh cần xem$/)?.[1] ?? 0), 0);
    const agree = (expected: number) => {
      expect(filterCount()).toBe(expected);
      expect(badgeSum()).toBe(expected);
    };
    agree(3);
    fireEvent.click(partButton(/^Mở đầu,/));
    agree(3); // lọc phần không đổi số
    fireEvent.click(screen.getByRole("button", { name: "Duyệt hết cảnh còn lại trong phần (1)" }));
    agree(2); // cảnh đã đánh dấu rời nhóm
    fireEvent.click(screen.getByRole("checkbox", { name: "Chỉ hiện cảnh cần xem (2)" }));
    agree(2);
    fireEvent.click(partButton(/^Tất cả/));
    fireEvent.click(screen.getByRole("button", { name: /^Duyệt hết cảnh còn lại/ }));
    agree(0);
    expect(within(partGroup()).getAllByText("✓")).toHaveLength(5);
  });

  it("U-state: dấu ✓ chỉ hiện khi mọi cảnh của phần đã được đánh dấu; ba số khớp nhau", () => {
    render(<Harness flagged={[]} />);
    // Không cảnh nào AI lưu ý (ô lọc 0), nhưng cả 4 cảnh chưa xem: tuyệt đối không có ✓.
    expect(screen.getByRole("checkbox", { name: "Chỉ hiện cảnh cần xem (0)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Duyệt hết cảnh còn lại (4)" })).toBeInTheDocument();
    expect(within(partGroup()).queryAllByText("✓")).toHaveLength(0);
    fireEvent.click(partButton(/^Mở đầu,/));
    fireEvent.click(screen.getByRole("button", { name: "Duyệt hết cảnh còn lại trong phần (1)" }));
    // Mới xong một phần: chỉ phần đó có ✓; "Tất cả" còn 3 cảnh chưa xem nên không có.
    expect(within(partButton(/^Mở đầu,/)).getByText("✓")).toBeInTheDocument();
    expect(within(partButton(/^Tất cả,/)).queryByText("✓")).not.toBeInTheDocument();
    expect(within(partGroup()).getAllByText("✓")).toHaveLength(1);
    fireEvent.click(partButton(/^Tất cả,/));
    expect(screen.getByRole("button", { name: "Duyệt hết cảnh còn lại (3)" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Duyệt hết cảnh còn lại (3)" }));
    expect(within(partGroup()).getAllByText("✓")).toHaveLength(5);
  });

  it("U-state: cảnh AI lưu ý chưa đánh dấu thì hiện '1 cần xem', không hiện ✓", () => {
    render(<Harness flagged={[1]} />);
    expect(within(partButton(/^Món ăn,/)).getByText("1 cần xem")).toBeInTheDocument();
    expect(within(partButton(/^Món ăn,/)).queryByText("✓")).not.toBeInTheDocument();
  });

  it("ô chọn tối: không dùng ô trắng của trình duyệt (U23-fix)", () => {
    render(<Harness />);
    const box = screen.getByRole("checkbox", { name: /^Chỉ hiện cảnh cần xem/ });
    expect(box).toHaveClass("ed-check", "appearance-none", "h-4", "w-4", "rounded", "bg-ed-sub", "checked:bg-ed-accent");
    expect(box).not.toHaveClass("accent-ed-accent");
  });

  it("vạch tên phần: vỏ ngoài căn giữa và giữ vạch, chỉ chữ trong xoay; phần đầu không có vạch trái (U23-fix)", () => {
    render(<Harness />);
    const dividers = screen.getAllByTestId("part-divider");
    for (const divider of dividers) {
      expect(divider).toHaveClass("items-center", "justify-center", "self-stretch");
      expect(divider.className).not.toMatch(/writing-mode|rotate/);
      expect(divider.firstElementChild?.className).toMatch(/writing-mode:vertical-rl/);
      expect(divider.firstElementChild?.className).toMatch(/rotate\(180deg\)/);
    }
    expect(dividers[0].className).not.toMatch(/border-l/);
    expect(dividers[1].className).toMatch(/border-l/);
  });

  it("nhãn chuyển cảnh căn giữa dưới hình thoi, rộng 72px, chữ 10px, dòng 1.15 (U23-fix, U6-fix)", () => {
    render(<Harness full />);
    for (const diamond of screen.getAllByTestId("transition-diamond")) {
      expect(diamond).toHaveClass("w-[72px]", "text-xs", "text-center", "items-center", "leading-[1.15]");
      expect(within(diamond).getByText(/./, { selector: "span.block" })).toHaveClass("w-full", "text-center");
    }
  });

  it("lọc theo phần: chỉ còn thẻ của phần đó, nút phần có aria-pressed", () => {
    render(<Harness />);
    fireEvent.click(partButton(/^Món ăn 2,/));
    expect(partButton(/^Món ăn 2,/)).toHaveAttribute("aria-pressed", "true");
    expect(partButton(/^Tất cả/)).toHaveAttribute("aria-pressed", "false");
    expect(cards()).toHaveLength(1);
    expect(cards()[0]).toHaveAccessibleName(/^Cảnh 3, /);
    fireEvent.click(partButton(/^Tất cả/));
    expect(cards()).toHaveLength(4);
  });

  it("khi xem tất cả có vạch ngăn tên phần; khi lọc một phần thì không", () => {
    render(<Harness />);
    const strip = screen.getByRole("region", { name: "Các cảnh" });
    expect(within(strip).getAllByTestId("part-divider").map((node) => node.textContent)).toEqual([
      "Mở đầu",
      "Món ăn",
      "Món ăn 2",
      "Kêu gọi",
    ]);
    fireEvent.click(partButton(/^Món ăn,/));
    expect(within(strip).queryAllByTestId("part-divider")).toHaveLength(0);
  });

  it("'Chỉ hiện cảnh cần xem' đếm cảnh AI báo và chỉ giữ cảnh cần xem cùng cảnh đang chọn", () => {
    render(<Harness />);
    const toggle = screen.getByRole("checkbox", { name: "Chỉ hiện cảnh cần xem (1)" });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    expect(toggle).toBeChecked();
    // cảnh 2 (AI báo) và cảnh 1 (đang chọn)
    expect(cards()).toHaveLength(2);
    fireEvent.click(cards()[1]);
    expect(cards()).toHaveLength(1);
    expect(cards()[0]).toHaveAccessibleName(/^Cảnh 2, /);
    fireEvent.click(toggle);
    expect(cards()).toHaveLength(4);
  });

  it("chấm màu theo quyết định: hợp, đổi, bỏ", () => {
    render(<Harness />);
    expect(cards()[0].querySelector('[data-dot="chua"]')).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Duyệt hết cảnh còn lại/ }));
    expect(cards()[0].querySelector('[data-dot="hop"]')).not.toBeNull();
    expect(cards()[0]).toHaveAccessibleName("Cảnh 1, Hợp");
  });

  it("'Duyệt hết cảnh còn lại' đánh dấu hợp mọi cảnh chưa xem rồi tự ẩn", () => {
    render(<Harness />);
    const bulk = screen.getByRole("button", { name: "Duyệt hết cảnh còn lại (4)" });
    fireEvent.click(bulk);
    expect(screen.queryByRole("button", { name: /^Duyệt hết cảnh còn lại/ })).not.toBeInTheDocument();
    for (const card of cards()) expect(card.getAttribute("aria-label")).toMatch(/, Hợp/);
    expect(within(partGroup()).getAllByText("✓")).toHaveLength(5);
  });

  it("'Duyệt hết' chỉ tính trong phần đang lọc và nói rõ là trong phần", () => {
    render(<Harness />);
    fireEvent.click(partButton(/^Món ăn,/));
    fireEvent.click(screen.getByRole("button", { name: "Duyệt hết cảnh còn lại trong phần (1)" }));
    fireEvent.click(partButton(/^Tất cả/));
    expect(cards()[0]).toHaveAccessibleName("Cảnh 1, Chưa xem");
    expect(cards()[1]).toHaveAccessibleName(/^Cảnh 2, Hợp/);
    expect(screen.getByRole("button", { name: "Duyệt hết cảnh còn lại (3)" })).toBeInTheDocument();
  });

  it("hình thoi chuyển cảnh chỉ hiện ở chế độ Đầy đủ, tô đặc khi là chuyển cảnh mạnh", () => {
    const { rerender } = render(<Harness full={false} />);
    expect(screen.queryByText("Mờ chồng")).not.toBeInTheDocument();
    rerender(<Harness full />);
    const diamonds = screen.getAllByTestId("transition-diamond");
    expect(diamonds).toHaveLength(3);
    expect(diamonds.map((node) => node.textContent)).toEqual(["Mờ chồng", "Phóng chuyển cảnh", "Vụt ngang nhoè"]);
    expect(diamonds.map((node) => node.getAttribute("data-strong"))).toEqual(["false", "true", "true"]);
  });

  it("bấm hình thoi báo ra cảnh cần đổi và hiện 'đã đổi' khi chuyển cảnh được sửa", () => {
    render(<Harness full withTransitionButton />);
    const first = screen.getByRole("button", { name: "Chuyển cảnh 2 sang 3: Phóng chuyển cảnh. Bấm để đổi" });
    expect(screen.queryByText("đã đổi")).not.toBeInTheDocument();
    fireEvent.click(first);
    expect(screen.getByText("đã đổi")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Chuyển cảnh 2 sang 3: Cắt thẳng. Bấm để đổi" })).toBeInTheDocument();
  });

  it("lọc phần ẩn hình thoi nối sang cảnh đang bị ẩn", () => {
    render(<Harness full />);
    fireEvent.click(partButton(/^Món ăn,/));
    expect(screen.queryAllByTestId("transition-diamond")).toHaveLength(0);
    fireEvent.click(partButton(/^Tất cả/));
    expect(screen.getAllByTestId("transition-diamond")).toHaveLength(3);
  });

  it("nút + nằm sau mỗi cảnh, báo cảnh đứng trước; cảnh cuối là thêm vào cuối video", () => {
    const onAddScene = vi.fn();
    render(<Harness onAddScene={onAddScene} />);
    expect(screen.getAllByRole("button", { name: /^Thêm cảnh vào / })).toHaveLength(4);
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh vào giữa cảnh 2 và 3" }));
    expect(onAddScene).toHaveBeenCalledWith(1);
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh vào cuối video" }));
    expect(onAddScene).toHaveBeenLastCalledWith(3);
  });

  it("không có nút + khi nơi dùng chưa đưa hành động thêm cảnh", () => {
    render(<Harness />);
    expect(screen.queryByRole("button", { name: /^Thêm cảnh vào / })).not.toBeInTheDocument();
  });

  it("dấu ? mở lời giải thích dải cảnh", () => {
    render(<Harness />);
    const help = screen.getByRole("button", { name: "Giải thích dải cảnh" });
    expect(help).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(help);
    expect(help).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("note")).toHaveTextContent(/Chọn phần/);
  });

  it("kịch bản không có cảnh thì báo rõ, không vẽ thẻ", () => {
    const empty = makeEditorTimeline();
    empty.data.tracks.video = [];
    empty.lineage = { ...empty.lineage, clips: [] };
    render(<Harness detail={empty} flagged={[]} />);
    expect(screen.getByText("Kịch bản này chưa có cảnh nào.")).toBeInTheDocument();
    expect(screen.queryAllByRole("button", { name: /^Cảnh \d+, / })).toHaveLength(0);
  });

  it("không có chữ kỹ thuật ở cả hai chế độ, kể cả khi mở lời giải thích", () => {
    const { container, rerender } = render(<Harness full withTransitionButton />);
    fireEvent.click(screen.getByRole("button", { name: "Giải thích dải cảnh" }));
    expectNoBannedWords(container);
    rerender(<Harness full={false} />);
    expectNoBannedWords(container);
  });
});
