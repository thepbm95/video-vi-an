import { fireEvent, render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import type { Placement } from "../editorFixtures.types";
import Stage, { type StageItem } from "./Stage";

// jsdom has no PointerEvent: without one, fireEvent.pointer* drops clientX/clientY and pointerId.
if (typeof window.PointerEvent === "undefined") {
  class PointerEventFake extends MouseEvent {
    pointerId: number;
    constructor(type: string, init: PointerEventInit = {}) {
      super(type, init);
      this.pointerId = init.pointerId ?? 1;
    }
  }
  (window as unknown as { PointerEvent: unknown }).PointerEvent = PointerEventFake;
}

const RECT = { left: 0, top: 0, right: 380, bottom: 676, width: 380, height: 676, x: 0, y: 0, toJSON: () => ({}) };

const centred: Placement = { x: 0.5, y: 0.5, scale: 1, rotation: 0 };
const items = (override: Partial<Placement> = {}): StageItem[] => [
  { id: "t0", kind: "text", label: "Phở bò nóng hổi", placement: { ...centred, y: 0.3, rotation: -6 } },
  { id: "t1", kind: "text", label: "Ghé quán nhé", placement: { ...centred, ...override } },
];

function setup(props: Partial<ComponentProps<typeof Stage>> = {}) {
  const handlers = { onSelect: vi.fn(), onChange: vi.fn(), onCommit: vi.fn(), onEditText: vi.fn() };
  const view = render(<Stage items={items()} selectedId={null} {...handlers} {...props} />);
  const stage = screen.getByTestId("stage");
  stage.getBoundingClientRect = () => RECT as DOMRect;
  return { ...view, stage, ...handlers };
}

const item = (id: string) => document.querySelector(`[data-drag="move:${id}"]`) as HTMLElement;
const handle = (kind: "scale" | "rotate", id = "t1") => document.querySelector(`[data-drag="${kind}:${id}"]`) as HTMLElement;

describe("Stage: ảnh cảnh lỗi (U-polish vòng 3)", () => {
  it("ảnh không tải được thì thay bằng khung chờ có biểu tượng, không để ảnh rách của trình duyệt", () => {
    const { container } = render(<Stage items={[]} selectedId={null} onSelect={vi.fn()} onChange={vi.fn()} imageUrl="/api/media/x" />);
    fireEvent.error(container.querySelector("img") as HTMLImageElement);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByTestId("stage-placeholder")).toBeInTheDocument();
  });
});

describe("Stage: thanh gợi ý trong khung (U-polish mục 7)", () => {
  it("chưa chọn chữ nào thì không có thanh gợi ý đè lên khung; chọn rồi mới nhắc cách kéo", () => {
    const { rerender } = render(<Stage items={items()} selectedId={null} onSelect={vi.fn()} onChange={vi.fn()} />);
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText("Bấm vào chữ để chỉnh")).toBeNull();
    rerender(<Stage items={items()} selectedId="t1" onSelect={vi.fn()} onChange={vi.fn()} />);
    expect(screen.getByRole("status")).toHaveTextContent("Kéo để dời");
  });
});

describe("Stage", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    delete (Element.prototype as { setPointerCapture?: unknown }).setPointerCapture;
  });

  it("draws every item at its centre, with its angle and a scaled text size", () => {
    setup({ items: items({ x: 0.25, y: 0.75, scale: 1.5, rotation: 12 }) });
    const first = item("t0");
    expect(first).toHaveTextContent("Phở bò nóng hổi");
    expect(first.style.left).toBe("50%");
    expect(first.style.top).toBe("30%");
    expect(first.style.transform).toContain("rotate(-6deg)");
    const second = item("t1");
    expect(second.style.left).toBe("25%");
    expect(second.style.top).toBe("75%");
    expect(second.style.transform).toContain("rotate(12deg)");
    expect(parseFloat(second.style.fontSize)).toBeCloseTo(parseFloat(first.style.fontSize) * 1.5, 3);
  });

  it("shows the corner handles, the round handle and the angle only on the selected item", () => {
    setup({ items: items({ rotation: 12 }), selectedId: "t1" });
    expect(document.querySelectorAll('[data-drag="scale:t1"]')).toHaveLength(4);
    expect(handle("rotate")).toBeInTheDocument();
    expect(screen.getByText("12°")).toBeInTheDocument();
    expect(document.querySelector('[data-drag="scale:t0"]')).toBeNull();
    expect(document.querySelector('[data-drag="rotate:t0"]')).toBeNull();
  });

  it("clicking an item selects it, clicking the empty stage clears the selection", () => {
    const { stage, onSelect } = setup();
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    expect(onSelect).toHaveBeenLastCalledWith("t1");
    fireEvent.pointerDown(stage, { clientX: 10, clientY: 10, pointerId: 1 });
    expect(onSelect).toHaveBeenLastCalledWith(null);
  });

  it("dragging an item moves it by the share of the stage the pointer travelled, then commits once", () => {
    const { stage, onChange, onCommit } = setup({ selectedId: "t1" });
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    fireEvent.pointerMove(stage, { clientX: 228, clientY: 405.6, pointerId: 1 });
    const [id, moved] = onChange.mock.calls.at(-1) as [string, Placement];
    expect(id).toBe("t1");
    expect(moved.x).toBeCloseTo(0.6, 3);
    expect(moved.y).toBeCloseTo(0.6, 3);
    expect(onCommit).not.toHaveBeenCalled();
    fireEvent.pointerUp(stage, { pointerId: 1 });
    expect(onCommit).toHaveBeenCalledTimes(1);
    expect(onCommit.mock.calls[0][0]).toBe("t1");
    expect(onCommit.mock.calls[0][1].x).toBeCloseTo(0.6, 3);
    fireEvent.pointerMove(stage, { clientX: 300, clientY: 500, pointerId: 1 });
    expect(onChange).toHaveBeenCalledTimes(1); // nothing follows after the pointer is up
  });

  it("a plain click without moving commits nothing", () => {
    const { stage, onCommit } = setup({ selectedId: "t1" });
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    fireEvent.pointerUp(stage, { pointerId: 1 });
    expect(onCommit).not.toHaveBeenCalled();
  });

  it("the item cannot be dragged out of the stage", () => {
    const { stage, onChange } = setup({ selectedId: "t1" });
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    fireEvent.pointerMove(stage, { clientX: 5000, clientY: -5000, pointerId: 1 });
    expect((onChange.mock.calls.at(-1) as [string, Placement])[1]).toMatchObject({ x: 1, y: 0 });
  });

  it("dragging a corner changes the size by the distance from the centre", () => {
    const { stage, onChange, onCommit } = setup({ selectedId: "t1" });
    fireEvent.pointerDown(handle("scale"), { clientX: 290, clientY: 338, pointerId: 1 });
    fireEvent.pointerMove(stage, { clientX: 340, clientY: 338, pointerId: 1 });
    expect((onChange.mock.calls.at(-1) as [string, Placement])[1]).toMatchObject({ scale: 1.5, x: 0.5, y: 0.5 });
    fireEvent.pointerUp(stage, { pointerId: 1 });
    expect(onCommit).toHaveBeenCalledTimes(1);
  });

  it("dragging the round handle turns the item, no more than 30 degrees", () => {
    const { stage, onChange } = setup({ selectedId: "t1" });
    fireEvent.pointerDown(handle("rotate"), { clientX: 190, clientY: 278, pointerId: 1 });
    const angle = (-80 * Math.PI) / 180;
    fireEvent.pointerMove(stage, { clientX: 190 + Math.cos(angle) * 60, clientY: 338 + Math.sin(angle) * 60, pointerId: 1 });
    expect((onChange.mock.calls.at(-1) as [string, Placement])[1].rotation).toBe(10);
    fireEvent.pointerMove(stage, { clientX: 400, clientY: 338, pointerId: 1 });
    expect((onChange.mock.calls.at(-1) as [string, Placement])[1].rotation).toBe(30);
  });

  it("works where jsdom has no setPointerCapture, and uses it where it exists", () => {
    const first = setup({ selectedId: "t1" });
    expect(() => fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 })).not.toThrow();
    first.unmount();
    const capture = vi.fn(() => {
      throw new Error("InvalidPointerId");
    });
    (Element.prototype as unknown as { setPointerCapture: unknown }).setPointerCapture = capture;
    const second = setup({ selectedId: "t1" });
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    expect(capture).toHaveBeenCalled(); // it threw, and the drag still starts
    fireEvent.pointerMove(second.stage, { clientX: 228, clientY: 338, pointerId: 1 });
    expect(second.onChange).toHaveBeenCalled();
  });

  it("a double tap on an item asks to edit its text", () => {
    const { onEditText } = setup();
    vi.setSystemTime(1_000);
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    vi.setSystemTime(1_200);
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    expect(onEditText).toHaveBeenCalledTimes(1);
    expect(onEditText).toHaveBeenCalledWith("t1");
  });

  it("two taps too far apart in time are not a double tap", () => {
    const { onEditText } = setup();
    vi.setSystemTime(1_000);
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    vi.setSystemTime(1_600);
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    expect(onEditText).not.toHaveBeenCalled();
  });

  it("arrow keys nudge the focused item and commit; Enter asks to edit", () => {
    const { onChange, onCommit, onEditText } = setup({ selectedId: "t1" });
    fireEvent.keyDown(item("t1"), { key: "ArrowRight" });
    expect((onChange.mock.calls.at(-1) as [string, Placement])[1].x).toBeCloseTo(0.51, 4);
    expect(onCommit).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(item("t1"), { key: "ArrowDown", shiftKey: true });
    expect((onChange.mock.calls.at(-1) as [string, Placement])[1].y).toBeCloseTo(0.55, 4);
    fireEvent.keyDown(item("t1"), { key: "Enter" });
    expect(onEditText).toHaveBeenCalledWith("t1");
  });

  it("the safe zone is drawn from the backend numbers and can be switched off", () => {
    setup();
    const zone = screen.getByTestId("safe-zone");
    expect(parseFloat(zone.style.left)).toBeCloseTo((60 / 1080) * 100, 2);
    expect(parseFloat(zone.style.right)).toBeCloseTo((120 / 1080) * 100, 2);
    expect(parseFloat(zone.style.top)).toBeCloseTo((200 / 1920) * 100, 2);
    expect(parseFloat(zone.style.bottom)).toBeCloseTo((480 / 1920) * 100, 2);
    const toggle = screen.getByRole("button", { name: "Vùng an toàn" });
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByTestId("safe-zone")).toBeNull();
  });

  it("tells when the selected item is outside the safe zone", () => {
    setup({ items: items({ x: 0.97 }), selectedId: "t1" });
    expect(item("t1")).toHaveAttribute("data-outside-safe", "true");
    expect(item("t0")).not.toHaveAttribute("data-outside-safe");
    expect(screen.getByRole("status")).toHaveTextContent("ngoài vùng an toàn");
  });

  it("read-only: nothing can be selected or dragged and there are no handles", () => {
    const { stage, onSelect, onChange } = setup({ editable: false, selectedId: "t1" });
    fireEvent.pointerDown(item("t1"), { clientX: 190, clientY: 338, pointerId: 1 });
    fireEvent.pointerMove(stage, { clientX: 250, clientY: 400, pointerId: 1 });
    expect(onSelect).not.toHaveBeenCalled();
    expect(onChange).not.toHaveBeenCalled();
    expect(document.querySelector("[data-drag^='scale']")).toBeNull();
  });

  it("shows the scene image when it has one", () => {
    setup({ imageUrl: "/api/media/clip-1.jpg", imageAlt: "Khung hình cảnh 2" });
    expect(screen.getByAltText("Khung hình cảnh 2")).toHaveAttribute("src", "/api/media/clip-1.jpg");
  });

  it("renders at the width asked for and keeps the 9:16 ratio", () => {
    setup({ width: 190 });
    expect(screen.getByTestId("stage").style.width).toBe("190px");
    expect(screen.getByTestId("stage").style.height).toBe("338px");
  });

  it("every visible sentence passes the banned-word filter", () => {
    const { container } = setup({ items: items({ x: 0.97 }), selectedId: "t1" });
    expectNoBannedWords(container);
  });
});

describe("Stage: bảng màu v3", () => {
  it("nút Vùng an toàn bật và tắt đều dùng hex v3, không còn màu Tailwind mặc định", () => {
    const { container } = setup();
    const toggle = screen.getByRole("button", { name: "Vùng an toàn" });
    expect(toggle.className).toContain("border-[#DDC5A5]");
    fireEvent.click(toggle);
    expect(toggle.className).toContain("bg-[#2A221E]");
    expect(container.innerHTML).not.toMatch(/\b(?:slate|emerald|teal|amber|red|stone|sky|cyan|green|zinc|gray)-\d{2,3}\b/);
  });
});

describe("Stage: sân khấu 9:16 tối", () => {
  it("có ảnh: nền #000, viền ấm mảnh và bóng sâu; rỗng thì nền #0F0C0A", () => {
    const { stage, unmount } = setup({ imageUrl: "/anh.jpg" });
    expect(stage.className).toContain("bg-black");
    expect(stage.className).not.toContain("#3A2823");
    expect(stage.style.boxShadow).toContain("rgba(221,197,165,0.12)");
    expect(stage.style.boxShadow).toContain("0 12px 40px");
    expect(stage.style.boxShadow).toContain("rgba(0,0,0,0.45)");
    unmount();
    const empty = setup();
    expect(empty.stage.className).toContain("bg-[#0F0C0A]");
    expect(empty.stage.className).not.toContain("bg-black");
  });
});
