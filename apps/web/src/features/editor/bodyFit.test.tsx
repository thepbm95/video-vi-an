import { act, fireEvent, render, screen, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BodyHeightProvider, useBodyHeight } from "./bodyFit";
import EditorFrame from "./EditorFrame";
import { makeEditorTimeline, makeLegacyEditorTimeline, makeTextOptions } from "./editorFixtures";
import { createEditorState } from "./editorModel";
import ReviewTab from "./review/ReviewTab";
import { stageHeightFor } from "./stage/stageGeometry";
import TextTab from "./text/TextTab";

/** Khung thân của editor: jsdom không có bố cục nên giả chiều cao và ResizeObserver. */
let bodyClient = 600;
let notify: (() => void) | null = null;
class FakeResizeObserver {
  constructor(callback: () => void) {
    notify = callback;
  }
  observe() {}
  disconnect() {}
  unobserve() {}
}

beforeEach(() => {
  window.localStorage.setItem("vian.editor.guide.seen", "1");
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.getAttribute("aria-label") === "Nội dung màn con" ? bodyClient : 0;
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  notify = null;
});

function Probe() {
  const height = useBodyHeight();
  return <p data-testid="probe">{height === null ? "chưa đo" : String(height)}</p>;
}

describe("useBodyHeight: EditorFrame báo chiều cao thân cho màn con", () => {
  const frame = (body?: boolean) =>
    render(
      <EditorFrame
        title="Video thử"
        statusLabel="Chưa dựng"
        left={<p>Trái</p>}
        stage={<Probe />}
        right={<p>Phải</p>}
        body={body ? <Probe /> : undefined}
      />
    );

  it("có body: đưa chiều cao ruột của khung thân (trừ đệm) cho màn con, và cập nhật khi khung đổi cỡ", () => {
    bodyClient = 600;
    frame(true);
    // jsdom không nạp Tailwind nên đệm = 0: ruột = clientHeight.
    expect(screen.getByTestId("probe")).toHaveTextContent("600");
    bodyClient = 539;
    act(() => notify?.());
    expect(screen.getByTestId("probe")).toHaveTextContent("539");
  });

  it("không có body (thân ba cột): màn con không nhận chiều cao, giữ cỡ cũ", () => {
    frame(false);
    expect(screen.getByTestId("probe")).toHaveTextContent("chưa đo");
  });

  it("ngoài EditorFrame: chưa đo", () => {
    render(<Probe />);
    expect(screen.getByTestId("probe")).toHaveTextContent("chưa đo");
  });
});

describe("Lời & chữ: sân khấu co theo chiều cao thân (U14-fit)", () => {
  const mount = (height: number | null, props: Partial<ComponentProps<typeof TextTab>> = {}) =>
    render(
      <BodyHeightProvider value={height}>
        <TextTab timelineId="tl-1" detail={makeLegacyEditorTimeline()} options={makeTextOptions()} {...props} />
      </BodyHeightProvider>
    );

  it("thân 539px: khung 9:16 + nút Vùng an toàn nằm gọn trong 539px, không vượt", () => {
    mount(539);
    const stage = screen.getByTestId("stage");
    const height = parseFloat(stage.style.height);
    const width = parseFloat(stage.style.width);
    expect(height + 44).toBeLessThanOrEqual(539);
    expect(width).toBe(278);
    expect(height).toBe(stageHeightFor(278));
  });

  it("thân cao: giữ khung 380 như trước; chưa đo: cũng 380", () => {
    mount(1100);
    expect(screen.getByTestId("stage").style.width).toBe("380px");
  });

  it("chưa đo (không có chiều cao): giữ 380", () => {
    mount(null);
    expect(screen.getByTestId("stage").style.width).toBe("380px");
  });

  it("ô sửa chữ tại chỗ đặt theo cỡ khung mới, không theo cỡ 380", () => {
    mount(539);
    const stage = screen.getByTestId("stage");
    fireEvent.keyDown(within(stage).getByText("Nóng hổi từng thìa"), { key: "Enter" });
    const input = screen.getByLabelText("Sửa chữ trên khung");
    const top = parseFloat(input.style.top);
    expect(top).toBeGreaterThan(0);
    expect(top).toBeLessThan(parseFloat(stage.style.height));
  });
});

describe("Xem & góp ý: video co theo chiều cao thân (U14-fit)", () => {
  const clips = createEditorState(makeEditorTimeline()).clips;
  const mount = (height: number | null) =>
    render(
      <BodyHeightProvider value={height}>
        <ReviewTab
          videoUrl="/api/media/review-1.mp4"
          clips={clips}
          marks={[]}
          onAddMark={vi.fn()}
          onSetMarkText={vi.fn()}
          onRemoveMark={vi.fn()}
          onOpenScene={vi.fn()}
        />
      </BodyHeightProvider>
    );

  it("thân 539px: video 9:16 + thanh phát (hộp 52px + khoảng cách 12px) nằm gọn trong 539px", () => {
    mount(539);
    const video = screen.getByTestId("review-video");
    const width = parseFloat(video.style.width);
    expect(width).toBe(266);
    // thanh phát nằm trong hộp (viền 1 + đệm 6 mỗi bên + nút 38px = 52px) cách video 12px
    expect((width * 16) / 9 + 64).toBeLessThanOrEqual(539 - 1);
  });

  it("thân cao hoặc chưa đo: giữ cách cũ (rộng tối đa 380, không đặt px)", () => {
    mount(null);
    expect(screen.getByTestId("review-video").style.width).toBe("");
    expect(screen.getByTestId("review-video")).toHaveClass("max-w-[380px]");
  });
});
