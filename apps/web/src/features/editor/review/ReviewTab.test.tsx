import { fireEvent, render, screen, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import { makeEditorTimeline } from "../editorFixtures";
import { createEditorState } from "../editorModel";
import { useTimelineEditor } from "../useTimelineEditor";
import ReviewTab, { REVIEW_HELP_TEXT } from "./ReviewTab";

const clips = createEditorState(makeEditorTimeline()).clips; // 4 cảnh: 0-3, 3-6,5, 6,5-9,5, 9,5-12 giây
const aiPoints = [
  { text: "Có đoạn hình bị đen", serious: false, atMs: 2000 },
  { text: "Chữ trên hình bị tràn khung", serious: true, atMs: 5000 },
];

// jsdom does not implement media playback: the fake keeps `paused` and fires the events a browser would.
let played = 0;
let paused = 0;
beforeEach(() => {
  played = 0;
  paused = 0;
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(function (this: HTMLMediaElement) {
    played += 1;
    this.dispatchEvent(new Event("play"));
    return Promise.resolve();
  });
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(function (this: HTMLMediaElement) {
    paused += 1;
    this.dispatchEvent(new Event("pause"));
  });
});

const player = () => screen.getByTestId("review-video") as HTMLVideoElement;
function setTime(video: HTMLVideoElement, seconds: number) {
  Object.defineProperty(video, "currentTime", { configurable: true, writable: true, value: seconds });
  fireEvent.timeUpdate(video);
}
function setDuration(video: HTMLVideoElement, seconds: number) {
  Object.defineProperty(video, "duration", { configurable: true, value: seconds });
  fireEvent.loadedMetadata(video);
}

function setup(props: Partial<ComponentProps<typeof ReviewTab>> = {}) {
  const handlers = {
    onAddMark: vi.fn(),
    onSetMarkText: vi.fn(),
    onRemoveMark: vi.fn(),
    onOpenScene: vi.fn(),
    onWatched: vi.fn(),
    onTimeChange: vi.fn(),
  };
  const view = render(<ReviewTab videoUrl="/api/media/review-1.mp4" clips={clips} marks={[]} aiPoints={aiPoints} {...handlers} {...props} />);
  return { ...view, ...handlers };
}

describe("ReviewTab: Xem & góp ý", () => {
  it("hiện video của bản dựng thử, không dùng nút điều khiển có sẵn của trình duyệt", () => {
    const { container } = setup();
    expect(player()).toHaveAttribute("src", "/api/media/review-1.mp4");
    expect(player().hasAttribute("controls")).toBe(false);
    expect(screen.getByText("Chưa có ghi chú nào trong lượt xem này.")).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("chưa có bản dựng thử: nói rõ, không có video, nút bị khoá", () => {
    setup({ videoUrl: null });
    expect(screen.queryByTestId("review-video")).toBeNull();
    expect(screen.getByText("Chưa có bản dựng thử để xem.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Góp ý tại đây" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Phát" })).toBeDisabled();
  });

  it("Phát / Tạm dừng đổi theo sự kiện của video", () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: "Phát" }));
    expect(played).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "Tạm dừng" }));
    expect(paused).toBe(1);
    expect(screen.getByRole("button", { name: "Phát" })).toBeInTheDocument();
  });

  it("giờ và cảnh đang phát theo thời gian của video; độ dài lấy từ video khi đã biết", () => {
    setup();
    expect(screen.getByTestId("review-time")).toHaveTextContent("00:00 / 00:12 · Cảnh 1");
    setTime(player(), 4.2);
    expect(screen.getByTestId("review-time")).toHaveTextContent("00:04 / 00:12 · Cảnh 2");
    setDuration(player(), 14);
    expect(screen.getByTestId("review-time")).toHaveTextContent("00:04 / 00:14 · Cảnh 2");
  });

  it("thanh tua: kéo tới 6,5 giây thì video nhảy tới đó, tạm dừng, đúng cảnh 3", () => {
    const { onTimeChange } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Phát" }));
    fireEvent.change(screen.getByLabelText("Vị trí trong video"), { target: { value: "65" } });
    expect(player().currentTime).toBeCloseTo(6.5);
    expect(paused).toBe(1);
    expect(screen.getByTestId("review-time")).toHaveTextContent("00:06 / 00:12 · Cảnh 3");
    expect(onTimeChange).toHaveBeenLastCalledWith(6500);
  });

  it("chấm AI kiểm nằm đúng chỗ trên thanh tua; bấm thì tua tới đó và dừng", () => {
    setup();
    setDuration(player(), 12);
    const dot = screen.getByRole("button", { name: "AI lưu ý lúc 00:05: Chữ trên hình bị tràn khung" });
    expect(dot.style.left).toBe(`${(5000 / 12000) * 100}%`);
    fireEvent.click(dot);
    expect(player().currentTime).toBe(5);
    expect(screen.getByTestId("review-time")).toHaveTextContent("00:05 / 00:12 · Cảnh 2");
    const list = screen.getByRole("list", { name: "Chỗ AI lưu ý" });
    fireEvent.click(within(list).getByRole("button", { name: /Có đoạn hình bị đen/ }));
    expect(player().currentTime).toBe(2);
  });

  it("không có điểm AI thì không vẽ chấm, không có danh sách", () => {
    setup({ aiPoints: [] });
    expect(screen.queryByRole("list", { name: "Chỗ AI lưu ý" })).toBeNull();
  });

  it("Góp ý tại đây: dừng video, hỏi ghi chú của đúng mốc, lưu thì báo (mốc, chữ)", () => {
    const { onAddMark } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Phát" }));
    setTime(player(), 4.2);
    fireEvent.click(screen.getByRole("button", { name: "Góp ý tại đây" }));
    expect(paused).toBe(1);
    const form = screen.getByRole("group", { name: "Ghi chú mới" });
    expect(within(form).getByText("00:04 · Cảnh 2")).toBeInTheDocument();
    const save = within(form).getByRole("button", { name: "Lưu ghi chú" });
    expect(save).toBeDisabled();
    fireEvent.change(within(form).getByLabelText("Bạn muốn sửa gì ở đây?"), { target: { value: "  Đoạn này hơi tối " } });
    fireEvent.click(save);
    expect(onAddMark).toHaveBeenCalledTimes(1);
    expect(onAddMark).toHaveBeenCalledWith(4200, "Đoạn này hơi tối");
    expect(screen.queryByRole("group", { name: "Ghi chú mới" })).toBeNull();
  });

  it("Enter lưu, Huỷ bỏ ghi chú nháp mà không báo gì", () => {
    const { onAddMark } = setup();
    setTime(player(), 1);
    fireEvent.click(screen.getByRole("button", { name: "Góp ý tại đây" }));
    const input = screen.getByLabelText("Bạn muốn sửa gì ở đây?");
    fireEvent.change(input, { target: { value: "Mở đầu chậm" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onAddMark).toHaveBeenCalledWith(1000, "Mở đầu chậm");
    fireEvent.click(screen.getByRole("button", { name: "Góp ý tại đây" }));
    fireEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    expect(onAddMark).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("group", { name: "Ghi chú mới" })).toBeNull();
  });

  it("đã duyệt (locked): không thêm được ghi chú", () => {
    setup({ locked: true });
    expect(screen.getByRole("button", { name: "Góp ý tại đây" })).toBeDisabled();
  });

  it("danh sách ghi chú: nhãn giờ + cảnh, sửa chữ, Mở cảnh, Xoá", () => {
    const marks = [
      { at_ms: 4200, clip_index: 1, text: "Đoạn này hơi tối" },
      { at_ms: 100, clip_index: 0, text: "Mở đầu chậm" },
    ];
    const { onSetMarkText, onOpenScene, onRemoveMark } = setup({ marks });
    const list = screen.getByRole("list", { name: "Ghi chú khi xem" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("00:04 · Cảnh 2")).toBeInTheDocument();
    expect(within(rows[1]).getByText("00:00 · Cảnh 1")).toBeInTheDocument();
    expect(screen.queryByText("Chưa có ghi chú nào trong lượt xem này.")).toBeNull();

    fireEvent.change(within(rows[1]).getByLabelText("Ghi chú"), { target: { value: "Mở đầu chậm quá" } });
    expect(onSetMarkText).toHaveBeenCalledWith(1, "Mở đầu chậm quá");
    fireEvent.change(within(rows[1]).getByLabelText("Ghi chú"), { target: { value: "  " } });
    expect(onSetMarkText).toHaveBeenCalledTimes(1);

    fireEvent.click(within(rows[0]).getByRole("button", { name: "Mở cảnh" }));
    expect(onOpenScene).toHaveBeenCalledWith(1);
    fireEvent.click(within(rows[1]).getByRole("button", { name: "Xoá" }));
    expect(onRemoveMark).toHaveBeenCalledWith(1);
  });

  it("onWatched chỉ báo một lần: khi xem gần hết hoặc hết video", () => {
    const { onWatched } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Phát" }));
    setDuration(player(), 12);
    setTime(player(), 5);
    expect(onWatched).not.toHaveBeenCalled();
    setTime(player(), 11.2);
    expect(onWatched).toHaveBeenCalledTimes(1);
    fireEvent.ended(player());
    setTime(player(), 11.9);
    expect(onWatched).toHaveBeenCalledTimes(1);
  });

  it("tua về cuối bằng thanh tua không tính là đã xem; phát hết (ended) thì tính", () => {
    const { onWatched } = setup();
    setDuration(player(), 12);
    fireEvent.change(screen.getByLabelText("Vị trí trong video"), { target: { value: "118" } });
    expect(onWatched).not.toHaveBeenCalled();
    fireEvent.ended(player());
    expect(onWatched).toHaveBeenCalledTimes(1);
  });
});

describe("ReviewTab: bảng màu phòng dựng (v3, sửa theo Neon)", () => {
  const marks = [{ at_ms: 4200, clip_index: 1, text: "Đoạn này hơi tối" }];
  const OLD_PALETTE = /\b(?:slate|emerald|teal|amber|red|stone|sky|cyan|green|zinc|gray)-\d{2,3}\b/;

  it("không còn màu xanh đen / emerald cũ ở bất kỳ trạng thái nào (thanh tua, ghi chú, ô soạn, AI)", () => {
    const { container } = setup({ marks });
    setTime(player(), 7);
    fireEvent.click(screen.getByRole("button", { name: "Góp ý tại đây" }));
    expect(container.innerHTML).not.toMatch(OLD_PALETTE);
    expect(container.innerHTML).toContain("#201A17");
    expect(container.innerHTML).toContain("#2A221E");
  });

  it("chưa có video và chưa có ghi chú cũng đúng bảng màu mới", () => {
    const { container } = setup({ videoUrl: null, aiPoints: [] });
    expect(container.innerHTML).not.toMatch(OLD_PALETTE);
  });

  it("nút chính (Góp ý tại đây, Lưu ghi chú) #9C5540 chữ trắng bo 10 cao 36; Huỷ #2A221E", () => {
    setup();
    setTime(player(), 7);
    const open = screen.getByRole("button", { name: "Góp ý tại đây" });
    for (const token of ["bg-[#9C5540]", "text-white", "rounded-[10px]", "min-h-9"]) expect(open.className).toContain(token);
    fireEvent.click(open);
    const save = screen.getByRole("button", { name: "Lưu ghi chú" });
    for (const token of ["bg-[#9C5540]", "text-white", "rounded-[10px]", "min-h-9"]) expect(save.className).toContain(token);
    expect(screen.getByRole("button", { name: "Huỷ" }).className).toContain("bg-[#2A221E]");
  });

  it("nút Phát 38px nền #F5EFE8 icon #161210; chấm AI 8px; mốc ghi chú vạch 3x12 màu #4FB3A6; cùng nằm trên rãnh tua", () => {
    setup({ marks });
    setDuration(player(), 12);
    const play = screen.getByRole("button", { name: "Phát" });
    for (const token of ["h-[38px]", "w-[38px]", "bg-[#F5EFE8]", "text-[#161210]"]) expect(play.className).toContain(token);
    const dot = screen.getByRole("button", { name: /AI lưu ý lúc 00:05/ });
    for (const token of ["h-2", "w-2", "bg-[#D9774A]", "border-[1.5px]", "border-[#161210]", "top-1/2", "-translate-y-1/2"]) expect(dot.className).toContain(token);
    const light = screen.getByRole("button", { name: /AI lưu ý lúc 00:02/ });
    expect(light.className).toContain("bg-[#E0A84F]");
    const tick = screen.getByTestId("review-mark-tick");
    for (const token of ["h-3", "w-[3px]", "rounded-sm", "bg-[#4FB3A6]", "top-1/2", "-translate-y-1/2"]) expect(tick.className).toContain(token);
    expect(tick.style.left).toBe(`${(4200 / 12000) * 100}%`);
    // Dấu mốc và thanh tua dùng chung một rãnh: cùng bọc inset 7px bằng nửa đầu kéo.
    expect(tick.parentElement).toBe(dot.parentElement);
  });

  it("thanh tua dùng kiểu ed-scrub và báo phần đã chạy qua biến --ed-p", () => {
    setup();
    setDuration(player(), 12);
    setTime(player(), 6);
    const slider = screen.getByLabelText("Vị trí trong video");
    expect(slider.className).toContain("ed-scrub");
    expect(slider.style.getPropertyValue("--ed-p")).toContain("0.5");
  });

  it("nút ? cạnh tiêu đề mở / đóng lời giải thích, không có từ cấm", () => {
    const { container } = setup();
    const help = screen.getByRole("button", { name: "Giải thích xem và góp ý" });
    expect(help).toHaveAttribute("aria-expanded", "false");
    expect(help).toHaveTextContent("?");
    expect(screen.queryByText(REVIEW_HELP_TEXT)).toBeNull();
    fireEvent.click(help);
    expect(help).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(REVIEW_HELP_TEXT)).toBeInTheDocument();
    expectNoBannedWords(container);
    fireEvent.click(help);
    expect(screen.queryByText(REVIEW_HELP_TEXT)).toBeNull();
  });

  it("câu hướng dẫn in đậm cụm Góp ý tại đây, câu chữ vẫn nguyên", () => {
    const { container } = setup();
    const bold = screen.getByText("Góp ý tại đây", { selector: "b" });
    expect(bold.className).toContain("text-[#F5EFE8]");
    expect(container.textContent).toContain("Bấm Góp ý tại đây khi thấy chỗ chưa ưng. Video dừng lại và ghi đúng cảnh đó.");
  });

  it("ảnh nhỏ 36x64 của cảnh trong thẻ ghi chú (theo cảnh của ghi chú); không có ảnh thì không vẽ", () => {
    const sceneImages = ["/api/media/keyframe-a-1", "/api/media/keyframe-b-1", null, undefined];
    const two = [...marks, { at_ms: 7000, clip_index: 2, text: "Cảnh không ảnh" }];
    const { unmount } = setup({ marks: two, sceneImages });
    const rows = within(screen.getByRole("list", { name: "Ghi chú khi xem" })).getAllByRole("listitem");
    const thumb = within(rows[0]).getByTestId("review-mark-thumb");
    expect(thumb).toHaveAttribute("src", "/api/media/keyframe-b-1");
    expect(thumb).toHaveAttribute("alt", "");
    for (const token of ["h-16", "w-9", "rounded-md"]) expect(thumb.className).toContain(token);
    expect(within(rows[1]).queryByTestId("review-mark-thumb")).toBeNull();
    unmount();
    setup({ marks });
    expect(screen.queryByTestId("review-mark-thumb")).toBeNull();
  });

  it("thẻ đang soạn cũng có ảnh nhỏ của cảnh đang xem và viền #DDC5A5", () => {
    setup({ sceneImages: ["/k0", "/k1", "/k2", "/k3"] });
    setTime(player(), 4.2);
    fireEvent.click(screen.getByRole("button", { name: "Góp ý tại đây" }));
    const form = screen.getByRole("group", { name: "Ghi chú mới" });
    expect(form.className).toContain("border-[#DDC5A5]");
    expect(within(form).getByTestId("review-mark-thumb")).toHaveAttribute("src", "/k1");
  });
});

describe("ReviewTab nối với editorModel: mốc gắn đúng cảnh theo giờ", () => {
  function Harness() {
    const editor = useTimelineEditor(makeEditorTimeline());
    harness = editor;
    return (
      <ReviewTab
        videoUrl="/x.mp4"
        clips={editor.state.clips}
        marks={editor.state.marks}
        onAddMark={editor.actions.addMark}
        onSetMarkText={editor.actions.setMarkText}
        onRemoveMark={editor.actions.removeMark}
        onOpenScene={editor.actions.select}
      />
    );
  }
  let harness: ReturnType<typeof useTimelineEditor>;

  function mark(seconds: number, text: string) {
    setTime(player(), seconds);
    fireEvent.click(screen.getByRole("button", { name: "Góp ý tại đây" }));
    fireEvent.change(screen.getByLabelText("Bạn muốn sửa gì ở đây?"), { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu ghi chú" }));
  }

  it("ghi chú ở 4,2 giây vào cảnh 2, ở 9,6 giây vào cảnh 4; đếm 'chờ gửi'; Mở cảnh chọn cảnh; sửa và xoá", () => {
    render(<Harness />);
    mark(4.2, "Đoạn này hơi tối");
    mark(9.6, "Kết hơi vội");
    expect(harness.state.marks).toEqual([
      { at_ms: 4200, clip_index: 1, text: "Đoạn này hơi tối" },
      { at_ms: 9600, clip_index: 3, text: "Kết hơi vội" },
    ]);
    expect(harness.pending.marks).toBe(2);
    expect(harness.batch().marks).toHaveLength(2);

    const rows = within(screen.getByRole("list", { name: "Ghi chú khi xem" })).getAllByRole("listitem");
    fireEvent.click(within(rows[1]).getByRole("button", { name: "Mở cảnh" }));
    expect(harness.selected).toBe(3);

    fireEvent.change(within(rows[0]).getByLabelText("Ghi chú"), { target: { value: "Tối quá" } });
    expect(harness.state.marks[0]).toEqual({ at_ms: 4200, clip_index: 1, text: "Tối quá" });
    fireEvent.click(within(rows[0]).getByRole("button", { name: "Xoá" }));
    expect(harness.state.marks.map((m) => m.text)).toEqual(["Kết hơi vội"]);
    expect(within(screen.getByRole("list", { name: "Ghi chú khi xem" })).getAllByRole("listitem")).toHaveLength(1);
  });

});

describe("ReviewTab: mở ở một mốc giờ (U13, từ màn AI báo)", () => {
  it("startAtMs: khi video đã biết độ dài thì tua tới mốc đó, báo giờ ra ngoài và hiện đúng giờ", () => {
    const { onTimeChange } = setup({ startAtMs: 5000 });
    setDuration(player(), 12);
    expect(player().currentTime).toBe(5);
    expect(onTimeChange).toHaveBeenCalledWith(5000);
    expect(screen.getByTestId("review-time")).toHaveTextContent("00:05 / 00:12");
  });

  it("không truyền startAtMs: xem từ đầu, không tua", () => {
    const { onTimeChange } = setup();
    setDuration(player(), 12);
    expect(player().currentTime).toBe(0);
    expect(onTimeChange).not.toHaveBeenCalled();
  });
});
