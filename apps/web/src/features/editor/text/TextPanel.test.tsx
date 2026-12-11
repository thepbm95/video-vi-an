import { fireEvent, render, screen, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import { makeOverlay, makePlacement, makeTextOptions } from "../editorFixtures";
import type { EditorTextOverlay, TextOptions } from "../editorFixtures.types";
import TextPanel from "./TextPanel";
import { HOOK_MOVED_NOTE } from "./textModel";

const body = (extra: Partial<EditorTextOverlay> = {}) =>
  makeOverlay({ text: "Nóng hổi từng thìa", style: "body", position: "bottom", ...extra });
const hook = (extra: Partial<EditorTextOverlay> = {}) =>
  makeOverlay({ text: "Món ngon chờ bạn", style: "hook_primary", position: "top", animation: "pop", ...extra });

function setup(overlay: EditorTextOverlay, props: Partial<ComponentProps<typeof TextPanel>> = {}) {
  const onAction = vi.fn();
  const onSaveHook = vi.fn();
  const view = render(
    <TextPanel overlay={overlay} index={1} options={makeTextOptions()} onAction={onAction} onSaveHook={onSaveHook} {...props} />
  );
  return { ...view, onAction, onSaveHook };
}

describe("TextPanel", () => {
  it("có đủ ô: nội dung, cỡ, góc xoay, kiểu chữ, màu nhấn, chữ hiện ra; không có chữ cấm", () => {
    const { container } = setup(body());
    expect(screen.getByLabelText("Nội dung")).toHaveValue("Nóng hổi từng thìa");
    expect(screen.getByLabelText("Cỡ chữ")).toHaveValue("100");
    expect(screen.getByLabelText("Góc xoay")).toHaveValue("0");
    expect(screen.getByLabelText("Kiểu chữ")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Màu nhấn" })).toBeInTheDocument();
    expect(screen.getByLabelText("Chữ hiện ra")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Xoá chữ này" })).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("chữ cũ chưa có placement: cỡ và góc xoay hiện giá trị trung tính, chưa có nút 'Về chỗ cũ'", () => {
    setup(body());
    expect(screen.queryByRole("button", { name: "Về chỗ cũ" })).toBeNull();
  });

  it("hiện đúng cỡ và góc của placement đã có; có nút 'Về chỗ cũ'", () => {
    const { onAction } = setup(body({ placement: makePlacement({ scale: 1.5, rotation: -12 }) }));
    expect(screen.getByLabelText("Cỡ chữ")).toHaveValue("150");
    expect(screen.getByLabelText("Góc xoay")).toHaveValue("-12");
    expect(screen.getByText("150%")).toBeInTheDocument();
    expect(screen.getByText("-12°")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Về chỗ cũ" }));
    expect(onAction).toHaveBeenCalledWith({ type: "clearPlacement", index: 1 });
  });

  it("giới hạn của thanh trượt lấy từ giới hạn placement (cỡ 50-200%, xoay ±30°)", () => {
    setup(body());
    expect(screen.getByLabelText("Cỡ chữ")).toHaveAttribute("min", "50");
    expect(screen.getByLabelText("Cỡ chữ")).toHaveAttribute("max", "200");
    expect(screen.getByLabelText("Góc xoay")).toHaveAttribute("min", "-30");
    expect(screen.getByLabelText("Góc xoay")).toHaveAttribute("max", "30");
  });

  it("gõ nội dung, kéo cỡ, kéo góc, 'Về 0°' bắn đúng hành động", () => {
    const { onAction } = setup(body());
    fireEvent.change(screen.getByLabelText("Nội dung"), { target: { value: "Thơm lừng" } });
    expect(onAction).toHaveBeenLastCalledWith({ type: "setText", index: 1, text: "Thơm lừng" });
    fireEvent.change(screen.getByLabelText("Cỡ chữ"), { target: { value: "135" } });
    expect(onAction).toHaveBeenLastCalledWith({ type: "patchPlacement", index: 1, patch: { scale: 1.35 } });
    fireEvent.change(screen.getByLabelText("Góc xoay"), { target: { value: "-8" } });
    expect(onAction).toHaveBeenLastCalledWith({ type: "patchPlacement", index: 1, patch: { rotation: -8 } });
    fireEvent.click(screen.getByRole("button", { name: "Về 0°" }));
    expect(onAction).toHaveBeenLastCalledWith({ type: "patchPlacement", index: 1, patch: { rotation: 0 } });
  });

  it("danh sách kiểu chữ lấy từ dữ liệu đưa vào, không ghi cứng", () => {
    const options: TextOptions = {
      looks: [{ id: "zz", label: "Kiểu thử A" }, { id: "yy", label: "Kiểu thử B" }],
      accents: [{ id: "m1", label: "Màu thử", color: "#112233" }],
      reveals: [{ id: "none", label: "Hiện ngay" }, { id: "xx", label: "Hiện thử" }],
    };
    setup(body(), { options });
    const looks = within(screen.getByLabelText("Kiểu chữ"));
    expect(looks.getAllByRole("option").map((o) => o.textContent)).toEqual(["Kiểu mặc định", "Kiểu thử A", "Kiểu thử B"]);
    expect(within(screen.getByRole("group", { name: "Màu nhấn" })).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Màu thử"]);
    expect(within(screen.getByLabelText("Chữ hiện ra")).getAllByRole("option").map((o) => o.textContent)).toEqual(["Hiện ngay", "Hiện thử"]);
  });

  it("danh sách rỗng thì ẩn phần đó (không có dữ liệu thì không bịa)", () => {
    setup(body(), { options: { looks: [], accents: [], reveals: [] } });
    expect(screen.queryByLabelText("Kiểu chữ")).toBeNull();
    expect(screen.queryByRole("group", { name: "Màu nhấn" })).toBeNull();
    expect(screen.queryByLabelText("Chữ hiện ra")).toBeNull();
    expect(screen.getByLabelText("Nội dung")).toBeInTheDocument();
  });

  it("đổi kiểu chữ; 'Kiểu mặc định' là bỏ chọn", () => {
    const { onAction } = setup(body({ look: "13" }));
    expect(screen.getByLabelText("Kiểu chữ")).toHaveValue("13");
    fireEvent.change(screen.getByLabelText("Kiểu chữ"), { target: { value: "5" } });
    expect(onAction).toHaveBeenLastCalledWith({ type: "setLook", index: 1, look: "5" });
    fireEvent.change(screen.getByLabelText("Kiểu chữ"), { target: { value: "" } });
    expect(onAction).toHaveBeenLastCalledWith({ type: "setLook", index: 1, look: null });
  });

  it("kiểu chữ đang dùng mà không có trong danh sách: hiện 'Kiểu khác', không mất giá trị", () => {
    setup(body({ look: "ma_la" }));
    const select = screen.getByLabelText("Kiểu chữ");
    expect(select).toHaveValue("ma_la");
    expect(within(select).getByRole("option", { name: "Kiểu khác" })).toBeInTheDocument();
  });

  it("màu nhấn: bấm để chọn, bấm lại ô đang chọn để bỏ", () => {
    const { onAction } = setup(body({ accent: "earth_orange" }));
    expect(screen.getByRole("button", { name: "Cam đất" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Be" })).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(screen.getByRole("button", { name: "Be" }));
    expect(onAction).toHaveBeenLastCalledWith({ type: "setAccent", index: 1, accent: "beige" });
    fireEvent.click(screen.getByRole("button", { name: "Cam đất" }));
    expect(onAction).toHaveBeenLastCalledWith({ type: "setAccent", index: 1, accent: null });
  });

  it("kiểu hiện: hiện giá trị hiện có và bắn setAnimation", () => {
    const { onAction } = setup(body({ animation: "fade" }));
    expect(screen.getByLabelText("Chữ hiện ra")).toHaveValue("fade");
    fireEvent.change(screen.getByLabelText("Chữ hiện ra"), { target: { value: "pop" } });
    expect(onAction).toHaveBeenLastCalledWith({ type: "setAnimation", index: 1, animation: "pop" });
  });

  it("chữ chưa có kiểu hiện (không có khoá animation) hiện là 'Hiện ngay'", () => {
    setup(body());
    expect(screen.getByLabelText("Chữ hiện ra")).toHaveValue("none");
  });

  it("xoá chữ bắn remove; chữ mở đầu thì không xoá được và nói rõ", () => {
    const first = setup(body());
    fireEvent.click(screen.getByRole("button", { name: "Xoá chữ này" }));
    expect(first.onAction).toHaveBeenCalledWith({ type: "remove", index: 1 });
    first.unmount();
    setup(hook());
    expect(screen.queryByRole("button", { name: "Xoá chữ này" })).toBeNull();
    expect(screen.getByText("Chữ mở đầu không xoá được, chỉ sửa chữ.")).toBeInTheDocument();
  });

  it("chữ mở đầu đã có placement: hiện đúng một dòng nhắc dùng kiểu bật lên; chữ khác thì không", () => {
    const first = setup(hook({ placement: makePlacement() }));
    expect(screen.getAllByText(HOOK_MOVED_NOTE)).toHaveLength(1);
    first.unmount();
    setup(hook());
    expect(screen.queryByText(HOOK_MOVED_NOTE)).toBeNull();
  });

  it("chữ mở đầu gõ khác bản đã lưu: có nút 'Lưu chữ mở đầu'; đang lưu thì khoá; lỗi và thông báo hiện ra", () => {
    const { onSaveHook, rerender } = setup(hook(), { hookNeedsSave: true });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ mở đầu" }));
    expect(onSaveHook).toHaveBeenCalledTimes(1);
    rerender(
      <TextPanel overlay={hook()} index={0} options={makeTextOptions()} onAction={vi.fn()} hookNeedsSave saving
        error={{ text: "Câu hook có 20 từ; tối đa 14 từ.", menuLink: false }} message="Đã lưu chữ mở đầu." />
    );
    expect(screen.getByRole("button", { name: "Lưu chữ mở đầu" })).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent("tối đa 14 từ");
    expect(screen.getByText("Đã lưu chữ mở đầu.")).toBeInTheDocument();
  });

  it("chữ khác chữ mở đầu thì không có nút lưu chữ mở đầu", () => {
    setup(body(), { hookNeedsSave: true });
    expect(screen.queryByRole("button", { name: "Lưu chữ mở đầu" })).toBeNull();
  });

  it("chữ trống: nhắc không để trống và không cho lưu chữ mở đầu", () => {
    setup(hook({ text: "  " }), { hookNeedsSave: true });
    expect(screen.getByText("Không để trống chữ.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu chữ mở đầu" })).toBeDisabled();
  });

  it("đã khoá (video đã duyệt): mọi ô và nút đều tắt", () => {
    setup(body({ placement: makePlacement({ scale: 1.2 }) }), { locked: true });
    for (const name of ["Nội dung", "Cỡ chữ", "Góc xoay", "Kiểu chữ", "Chữ hiện ra"]) {
      expect(screen.getByLabelText(name)).toBeDisabled();
    }
    for (const name of ["Về 0°", "Về chỗ cũ", "Xoá chữ này", "Be"]) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
  });
});

describe("TextPanel: bảng màu v3", () => {
  const OLD_PALETTE = /\b(?:slate|emerald|teal|amber|red|stone|sky|cyan|green|zinc|gray)-\d{2,3}\b/;

  it("mọi trạng thái của panel (ô, nút, nhắc lỗi, thông báo, chữ đã dời) dùng hex v3, không còn màu Tailwind mặc định", () => {
    const options = makeTextOptions();
    const plain = setup(body({ accent: options.accents[0].id, placement: makePlacement() }), { options });
    expect(plain.container.innerHTML).not.toMatch(OLD_PALETTE);
    expect(plain.container.innerHTML).toContain("#201A17");
    expect(plain.container.innerHTML).toContain("border-[#F5EFE8]");
    expect(screen.getByLabelText("Cỡ chữ").className).toContain("accent-[#DDC5A5]");
    expect(screen.getByLabelText("Góc xoay").className).toContain("accent-[#DDC5A5]");
    plain.unmount();

    const blank = setup(body({ text: "  " }));
    expect(blank.container.innerHTML).not.toMatch(OLD_PALETTE);
    blank.unmount();

    const saving = setup(hook({ placement: makePlacement() }), {
      hookNeedsSave: true,
      error: { text: "Câu hook có 20 từ; tối đa 14 từ.", menuLink: false },
      message: "Đã lưu chữ mở đầu.",
    });
    expect(saving.container.innerHTML).not.toMatch(OLD_PALETTE);
    expect(saving.container.innerHTML).toContain("#9C5540");
    expect(screen.getByRole("alert")).toHaveTextContent("tối đa 14 từ");
  });
});

describe("TextPanel: lớp màu v3 (Neon K1)", () => {
  it("thẻ panel #201A17, ô nhập và ô chọn #2A221E để nổi lên khỏi thẻ", () => {
    const { container } = setup(body());
    expect((container.firstElementChild as HTMLElement).className).toContain("bg-[#201A17]");
    for (const name of ["Nội dung", "Kiểu chữ", "Chữ hiện ra"]) {
      expect(screen.getByLabelText(name).className).toContain("bg-[#2A221E]");
    }
  });

  it("chấm màu đang chọn viền dày 3px #F5EFE8; chấm chưa chọn viền mảnh", () => {
    const options = makeTextOptions();
    setup(body({ accent: options.accents[0].id }), { options });
    const dots = within(screen.getByRole("group", { name: "Màu nhấn" })).getAllByRole("button");
    const on = dots.find((dot) => dot.getAttribute("aria-pressed") === "true") as HTMLElement;
    const off = dots.find((dot) => dot.getAttribute("aria-pressed") === "false") as HTMLElement;
    expect(on.className).toContain("border-[3px]");
    expect(on.className).toContain("border-[#F5EFE8]");
    expect(off.className).not.toContain("border-[3px]");
  });

  it("'Xoá chữ này' là nút chữ gạch chân #BFB3A6, không viền không nền", () => {
    setup(body());
    const remove = screen.getByRole("button", { name: "Xoá chữ này" });
    expect(remove.className).toContain("text-[#BFB3A6]");
    expect(remove.className).toContain("underline");
    expect(remove.className).not.toMatch(/\bborder\b|bg-\[/);
  });
});

describe("TextPanel: cụm chữ cần tô nổi", () => {
  it("kiểu Tô nổi: hiện từng từ của chữ, từ trong cụm được đánh dấu; bấm từ gửi cụm mới", () => {
    const { onAction, container } = setup(body({ text: "Chả cá lăng nướng", animation: "highlight", highlight_text: "cá lăng" }));
    const group = screen.getByRole("group", { name: "Cụm chữ cần tô nổi" });
    const words = within(group).getAllByRole("button");
    expect(words.map((word) => word.textContent)).toEqual(["Chả", "cá", "lăng", "nướng"]);
    expect(words.map((word) => word.getAttribute("aria-pressed"))).toEqual(["false", "true", "true", "false"]);
    fireEvent.click(within(group).getByRole("button", { name: "nướng" }));
    expect(onAction).toHaveBeenCalledWith({ type: "setHighlight", index: 1, phrase: "cá lăng nướng" });
    fireEvent.click(within(group).getByRole("button", { name: "Chả" }));
    expect(onAction).toHaveBeenLastCalledWith({ type: "setHighlight", index: 1, phrase: "Chả cá lăng" });
    expectNoBannedWords(container);
  });

  it("kiểu khác thì không hỏi cụm; video đã duyệt thì khoá các từ", () => {
    const { unmount } = setup(body({ animation: "fade" }));
    expect(screen.queryByRole("group", { name: "Cụm chữ cần tô nổi" })).toBeNull();
    unmount();
    setup(body({ animation: "highlight", highlight_text: "Nóng" }), { locked: true });
    for (const word of within(screen.getByRole("group", { name: "Cụm chữ cần tô nổi" })).getAllByRole("button")) expect(word).toBeDisabled();
  });

  it("danh sách kiểu hiện rỗng thì ẩn cả ô Chữ hiện ra", () => {
    setup(body(), { options: makeTextOptions({ reveals: [] }) });
    expect(screen.queryByLabelText("Chữ hiện ra")).toBeNull();
  });
});
