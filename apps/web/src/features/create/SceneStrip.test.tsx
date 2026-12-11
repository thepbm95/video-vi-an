import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { LineageClip } from "@/lib/api";
import SceneStrip from "./SceneStrip";
import { expectNoBannedWords } from "@/test/visibleText";

const clip = (index: number, start: number, duration: number, keyframes: string[] = []): LineageClip => ({
  index,
  scene_id: `scene-${index}`,
  duration_ms: duration,
  source_in_ms: 0,
  source_out_ms: duration,
  timeline_in_ms: start,
  layout: "single",
  panels: [],
  scene: { id: `scene-${index}`, start_ms: 0, end_ms: duration, keyframe_urls: keyframes, transcript: null, dishes: [], owner_confirmed: false, has_source_text: false },
  source: null,
});

type Panel = LineageClip["panels"][number];

/** A clip cut from `sourceIn` to `sourceOut` of a scene that runs `sceneStart`..`sceneEnd`. */
const cut = (
  index: number,
  sceneStart: number,
  sceneEnd: number,
  sourceIn: number,
  sourceOut: number,
  keyframes: string[]
): LineageClip => ({
  ...clip(index, index * 10000, sourceOut - sourceIn),
  source_in_ms: sourceIn,
  source_out_ms: sourceOut,
  scene: { id: `scene-${index}`, start_ms: sceneStart, end_ms: sceneEnd, keyframe_urls: keyframes, transcript: null, dishes: [], owner_confirmed: false, has_source_text: false },
});

const panel = (sceneId: string, keyframes: string[]): Panel => ({
  scene_id: sceneId,
  source_in_ms: 0,
  source_out_ms: 2000,
  label: null,
  scene: { id: sceneId, start_ms: 0, end_ms: 9000, keyframe_urls: keyframes, transcript: null, dishes: [], owner_confirmed: false, has_source_text: false },
});

describe("SceneStrip: dải cảnh của kịch bản", () => {
  it("mỗi cảnh có ảnh nhỏ, chữ hiện trên cảnh và thời lượng", () => {
    const { container } = render(
      <SceneStrip
        clips={[clip(0, 0, 3000, ["/api/media/kf-1"]), clip(1, 3000, 4500)]}
        overlays={[{ text: "Nóng hổi từng thìa", startMs: 0, endMs: 2500, style: "hook_primary" }]}
      />
    );
    const cards = screen.getAllByTestId("scene-card");
    expect(cards).toHaveLength(2);
    expect(within(cards[0]).getByRole("img", { name: "Cảnh 1" })).toHaveAttribute("src", "/api/media/kf-1");
    expect(within(cards[0]).getByText("Nóng hổi từng thìa")).toBeInTheDocument();
    expect(within(cards[0]).getByText("Cảnh 1 · 3,0 giây")).toBeInTheDocument();
    expect(within(cards[1]).getByText("Chưa có ảnh")).toBeInTheDocument();
    expect(within(cards[1]).getByText("Cảnh 2 · 4,5 giây")).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("không có cảnh thì nói rõ", () => {
    render(<SceneStrip clips={[]} overlays={[]} />);
    expect(screen.getByText("Kịch bản này chưa có cảnh nào để xem trước.")).toBeInTheDocument();
  });

  it("cảnh có hiệu ứng hiện nhãn lời thường; thẻ kết thúc nằm cuối dải", () => {
    const effects = {
      clips: [
        { motion: "zoom_in", layout: null, numeral: null, sticker: null, steam: false, glassTag: false, tick: null },
        { motion: null, layout: "split3", numeral: null, sticker: null, steam: false, glassTag: false, tick: null },
      ],
      texts: [{ startMs: 0, endMs: 2500, animation: "pop" }],
      endCard: true,
    };
    const { container } = render(<SceneStrip clips={[clip(0, 0, 3000), clip(1, 3000, 4500)]} overlays={[]} effects={effects} />);
    const cards = screen.getAllByTestId("scene-card");
    expect(within(cards[0]).getAllByTestId("effect-label").map((e) => e.textContent)).toEqual(["Phóng chậm", "Bật lên"]);
    expect(within(cards[1]).getAllByTestId("effect-label").map((e) => e.textContent)).toEqual(["Ba ô"]);
    expect(within(screen.getByTestId("end-card")).getByText("Thẻ kết thúc · 2,5 giây")).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("giá trị mặc định hoặc lạ không hiện nhãn, không lộ khoá thô", () => {
    const effects = {
      clips: [
        { motion: "none", layout: "single", numeral: null, sticker: null, steam: false, glassTag: false, tick: null },
        { motion: "wobble", layout: null, numeral: null, sticker: null, steam: false, glassTag: false, tick: null },
      ],
      texts: [{ startMs: 0, endMs: 1000, animation: "none" }],
      endCard: false,
    };
    const { container } = render(<SceneStrip clips={[clip(0, 0, 3000), clip(1, 3000, 4500)]} overlays={[]} effects={effects} />);
    expect(screen.queryAllByTestId("effect-label")).toEqual([]);
    expect(screen.queryByTestId("end-card")).toBeNull();
    expect(container.textContent).not.toMatch(/wobble|zoom_in|split3|end_card/);
  });

  it("ảnh của cảnh là khung gần chỗ clip cắt, không luôn là khung đầu", () => {
    const keys = ["/api/media/kf-1", "/api/media/kf-2", "/api/media/kf-3"];
    render(<SceneStrip clips={[cut(0, 0, 9000, 0, 2000, keys), cut(1, 0, 9000, 7000, 9000, keys)]} overlays={[]} />);
    const cards = screen.getAllByTestId("scene-card");
    expect(within(cards[0]).getByRole("img", { name: "Cảnh 1" })).toHaveAttribute("src", "/api/media/kf-1");
    expect(within(cards[1]).getByRole("img", { name: "Cảnh 2" })).toHaveAttribute("src", "/api/media/kf-3");
  });

  it("clip ghép bốn ô hiện ảnh của cả bốn ô, kèm nhãn kiểu ghép", () => {
    const { container } = render(
      <SceneStrip
        clips={[
          {
            ...cut(0, 0, 9000, 0, 2000, ["/api/media/a-1"]),
            layout: "grid4",
            panels: [panel("p1", ["/api/media/b-1"]), panel("p2", ["/api/media/c-1"]), panel("p3", ["/api/media/d-1"])],
          },
        ]}
        overlays={[]}
      />
    );
    const card = screen.getByTestId("scene-card");
    const images = within(card).getAllByRole("img");
    expect(images.map((img) => img.getAttribute("alt"))).toEqual(["Cảnh 1", "Cảnh 1, ô 2", "Cảnh 1, ô 3", "Cảnh 1, ô 4"]);
    expect(images.map((img) => img.getAttribute("src"))).toEqual([
      "/api/media/a-1",
      "/api/media/b-1",
      "/api/media/c-1",
      "/api/media/d-1",
    ]);
    expect(within(card).getByTestId("layout-label")).toHaveTextContent("Lưới bốn ô");
    expectNoBannedWords(container);
  });

  it("ô phụ không có ảnh ghi chưa có ảnh, các ô khác vẫn hiện ảnh", () => {
    render(
      <SceneStrip
        clips={[
          {
            ...cut(0, 0, 9000, 0, 2000, ["/api/media/a-1"]),
            layout: "split2",
            panels: [panel("p1", [])],
          },
        ]}
        overlays={[]}
      />
    );
    const card = screen.getByTestId("scene-card");
    expect(within(card).getAllByRole("img")).toHaveLength(1);
    expect(within(card).getByText("Chưa có ảnh")).toBeInTheDocument();
    expect(within(card).getByTestId("layout-label")).toHaveTextContent("Hai ô");
  });

  it("mỗi cảnh hiện phần của video theo beat chứa cảnh đó; không có beat thì không có nhãn", () => {
    const beats = [
      { role: "hook", sceneIds: ["scene-0"] },
      { role: "cta", sceneIds: ["scene-1"] },
    ];
    const { container } = render(
      <SceneStrip clips={[clip(0, 0, 3000), clip(1, 3000, 4500), clip(2, 7500, 1000)]} overlays={[]} beats={beats} />
    );
    const cards = screen.getAllByTestId("scene-card");
    expect(within(cards[0]).getByTestId("part-label")).toHaveTextContent("Mở đầu");
    expect(within(cards[1]).getByTestId("part-label")).toHaveTextContent("Kêu gọi");
    expect(within(cards[2]).queryByTestId("part-label")).toBeNull();
    expectNoBannedWords(container);
  });

  it("không có beats (timeline cũ) thì dải hiện như trước, không nhãn phần", () => {
    render(<SceneStrip clips={[clip(0, 0, 3000, ["/api/media/kf-1"])]} overlays={[]} />);
    expect(screen.queryByTestId("part-label")).toBeNull();
    expect(screen.getByRole("img", { name: "Cảnh 1" })).toBeInTheDocument();
  });
});
