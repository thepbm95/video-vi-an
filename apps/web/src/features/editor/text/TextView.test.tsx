import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";
import { asTimelineDetail, makeEditorTimeline } from "../editorFixtures";
import * as overlayApi from "./overlayApi";
import TextView, { TEXT_DIRTY, TEXT_SAVED, TEXT_SAVE_LABEL, TEXT_STALE } from "./TextView";

vi.mock("@/lib/api");
vi.mock("./overlayApi", async () => {
  const actual = await vi.importActual<typeof import("./overlayApi")>("./overlayApi");
  return { ...actual, saveOverlays: vi.fn(), getFormatAnimations: vi.fn() };
});

if (typeof window.PointerEvent === "undefined") {
  (window as unknown as { PointerEvent: unknown }).PointerEvent = class extends MouseEvent {};
}

const start = () => asTimelineDetail({ ...makeEditorTimeline(), updated_at: "2026-12-10T03:00:00Z" });

function setup(onDetail = vi.fn(), locked = false) {
  const detail = start();
  const view = render(<TextView detail={detail} onDetail={onDetail} locked={locked} />);
  return { ...view, detail, onDetail };
}

const saveButton = () => screen.queryByRole("button", { name: TEXT_SAVE_LABEL });

describe("TextView: tab chữ nối máy chủ", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(overlayApi.getFormatAnimations).mockRejectedValue(new Error("offline"));
  });

  it("chưa sửa gì thì thanh lưu ghim ở cuối cột phải với một nút duy nhất, đang khoá, không có lời nhắc", () => {
    setup();
    expect(screen.getAllByRole("button", { name: /^Lưu chữ$|^Lưu chữ đã sửa$/ })).toHaveLength(1);
    expect(saveButton()).toBeDisabled();
    expect(screen.queryByText(TEXT_DIRTY)).not.toBeInTheDocument();
    // thanh lưu nằm trong cột phải, không phải thanh nổi đè nội dung
    expect(saveButton()?.closest("aside")).toHaveAttribute("aria-label", "Chữ và lời trên video");
  });

  it("thêm một chữ: hiện 'chưa lưu' và nút lưu; bấm lưu gọi saveOverlays một lần với bản đang sửa", async () => {
    const saved = start();
    vi.mocked(overlayApi.saveOverlays).mockResolvedValue({ detail: saved, warnings: ["Chữ gần mép khung."] });
    const { onDetail, detail, container } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    expect(screen.getByText(TEXT_DIRTY)).toBeInTheDocument();
    fireEvent.click(saveButton() as HTMLElement);
    await waitFor(() => expect(onDetail).toHaveBeenCalledWith(saved));
    expect(overlayApi.saveOverlays).toHaveBeenCalledTimes(1);
    const [id, from, local] = vi.mocked(overlayApi.saveOverlays).mock.calls[0];
    expect(id).toBe(detail.id);
    expect(from).toBe(detail);
    expect(local.some((overlay) => overlay.text === "Chữ mới")).toBe(true);
    expect(await screen.findByText(TEXT_SAVED)).toBeInTheDocument();
    // câu báo của máy chủ ở một dòng riêng, không dính vào câu "Đã lưu"
    expect(screen.getByText("Chữ gần mép khung.")).not.toBe(screen.getByText(TEXT_SAVED));
    expectNoBannedWords(container);
  });

  it("chữ trên khung và chú thích lưu chung bằng một nút: chú thích đi đường /text trước, bản máy chủ mới là gốc cho lần lưu chữ trên khung", async () => {
    const afterCaption = { ...start(), caption: "Chú thích mới", updated_at: "2026-12-10T03:05:00Z" } as api.TimelineDetail;
    vi.mocked(api.editTimelineText).mockResolvedValue(afterCaption);
    vi.mocked(overlayApi.saveOverlays).mockResolvedValue({ detail: afterCaption, warnings: [] });
    const { onDetail } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    fireEvent.change(screen.getByLabelText("Chú thích"), { target: { value: "Chú thích mới" } });
    // không còn nút "Lưu chữ" riêng của ô chú thích
    expect(screen.getAllByRole("button", { name: /^Lưu chữ/ })).toHaveLength(1);
    fireEvent.click(saveButton() as HTMLElement);
    await waitFor(() => expect(overlayApi.saveOverlays).toHaveBeenCalledTimes(1));
    expect(api.editTimelineText).toHaveBeenCalledWith(expect.any(String), { caption: "Chú thích mới" });
    expect(vi.mocked(overlayApi.saveOverlays).mock.calls[0][1]).toBe(afterCaption);
    expect(onDetail).toHaveBeenCalledWith(afterCaption);
  });

  it("chỉ sửa chú thích: vẫn bấm 'Lưu chữ đã sửa', không gọi lưu chữ trên khung", async () => {
    const afterCaption = { ...start(), caption: "Chú thích mới", updated_at: "2026-12-10T03:05:00Z" } as api.TimelineDetail;
    vi.mocked(api.editTimelineText).mockResolvedValue(afterCaption);
    setup();
    fireEvent.change(screen.getByLabelText("Chú thích"), { target: { value: "Chú thích mới" } });
    fireEvent.click(saveButton() as HTMLElement);
    await waitFor(() => expect(api.editTimelineText).toHaveBeenCalledTimes(1));
    expect(overlayApi.saveOverlays).not.toHaveBeenCalled();
    expect(await screen.findByText(TEXT_SAVED)).toBeInTheDocument();
  });

  it("chữ để trống thì khoá nút lưu và nói lý do", () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    fireEvent.change(screen.getByLabelText("Nội dung"), { target: { value: "   " } });
    expect(screen.getByText(/Chữ để trống thì chưa lưu được/)).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    expect(overlayApi.saveOverlays).not.toHaveBeenCalled();
  });

  it("máy chủ từ chối: nói bằng tiếng Việt, bản máy chủ không đổi, vẫn sửa tiếp được", async () => {
    vi.mocked(overlayApi.saveOverlays).mockRejectedValue(new Error("text_safe_zone Traceback"));
    const { onDetail, container } = setup();
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    fireEvent.click(saveButton() as HTMLElement);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Chưa lưu được chữ|Không lưu được/);
    expect(onDetail).not.toHaveBeenCalled();
    expect(saveButton()).toBeEnabled();
    expectNoBannedWords(container);
  });

  it("bản chưa có mốc giờ sửa: câu riêng, không gọi tiếp", async () => {
    vi.mocked(overlayApi.saveOverlays).mockRejectedValue(new overlayApi.MissingUpdatedAt());
    setup();
    fireEvent.click(screen.getByRole("button", { name: "Thêm chữ" }));
    fireEvent.click(saveButton() as HTMLElement);
    expect(await screen.findByRole("alert")).toHaveTextContent(TEXT_STALE);
  });

  it("video đã duyệt (locked): không lưu được", () => {
    setup(vi.fn(), true);
    expect(screen.getByRole("button", { name: "Thêm chữ" })).toBeDisabled();
  });

  it("chữ mở đầu lưu bằng nút riêng của tab chữ: bản máy chủ mới đi lên qua onDetail, không qua saveOverlays", async () => {
    const next = { ...start(), hook: "Chữ mở đầu mới", updated_at: "2026-12-10T03:09:00Z" } as api.TimelineDetail;
    vi.mocked(api.editTimelineText).mockResolvedValue(next);
    const { onDetail } = setup();
    fireEvent.click(screen.getByRole("button", { name: /^Chữ mở đầu/ }));
    fireEvent.change(screen.getByLabelText("Nội dung"), { target: { value: "Chữ mở đầu mới" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ mở đầu" }));
    await waitFor(() => expect(onDetail).toHaveBeenCalledWith(next));
    expect(api.editTimelineText).toHaveBeenCalledWith(expect.any(String), { hook: "Chữ mở đầu mới" });
    expect(overlayApi.saveOverlays).not.toHaveBeenCalled();
  });
});

describe("TextView: Chữ hiện ra theo kiểu video (E-anim)", () => {
  const ANIMATIONS: overlayApi.FormatAnimations = {
    format: "story",
    name: "Kể chuyện",
    animations: [
      { id: "none", label: "Hiện ngay" },
      { id: "fade", label: "Hiện dần" },
      { id: "highlight", label: "Tô nổi" },
    ],
  };
  const openBodyText = () => fireEvent.click(screen.getByRole("button", { name: /^Chữ trên cảnh/ }));

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(overlayApi.getFormatAnimations).mockResolvedValue(ANIMATIONS);
  });

  it("hỏi máy chủ theo kiểu video của kịch bản và đưa đúng các kiểu đó vào ô Chữ hiện ra", async () => {
    const { detail, container } = setup();
    openBodyText();
    const select = (await screen.findByLabelText("Chữ hiện ra")) as HTMLSelectElement;
    expect(overlayApi.getFormatAnimations).toHaveBeenCalledWith(detail.format);
    expect(Array.from(select.options).map((option) => option.textContent)).toEqual(["Hiện ngay", "Hiện dần", "Tô nổi"]);
    expectNoBannedWords(container);
  });

  it("không đọc được danh sách thì ẩn ô, không đưa danh sách đoán", async () => {
    vi.mocked(overlayApi.getFormatAnimations).mockRejectedValue(new Error("offline"));
    setup();
    openBodyText();
    await waitFor(() => expect(overlayApi.getFormatAnimations).toHaveBeenCalled());
    expect(screen.queryByLabelText("Chữ hiện ra")).toBeNull();
  });

  it("chọn Tô nổi: từ đầu được chọn sẵn, đổi sang cụm khác, lưu gửi đúng kiểu hiện và cụm; câu hạ cấp của máy chủ hiện ra", async () => {
    const saved = start();
    vi.mocked(overlayApi.saveOverlays).mockResolvedValue({
      detail: saved,
      warnings: ["Chữ đang xoay nên được dựng thành kiểu “Hiện dần”.", "Timeline lỗi"],
    });
    const { container } = setup();
    openBodyText();
    const select = await screen.findByLabelText("Chữ hiện ra");
    fireEvent.change(select, { target: { value: "highlight" } });
    const group = screen.getByRole("group", { name: "Cụm chữ cần tô nổi" });
    const words = within(group).getAllByRole("button");
    expect(words[0]).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(words[words.length - 1]);
    expect(screen.getByText(TEXT_DIRTY)).toBeInTheDocument();
    fireEvent.click(saveButton() as HTMLElement);
    await waitFor(() => expect(overlayApi.saveOverlays).toHaveBeenCalledTimes(1));
    const local = vi.mocked(overlayApi.saveOverlays).mock.calls[0][2];
    const edited = local.find((overlay) => overlay.animation === "highlight");
    expect(edited?.highlight_text).toBeTruthy();
    expect(edited?.text).toContain(edited?.highlight_text as string);
    expect(await screen.findByText(TEXT_SAVED)).toBeInTheDocument();
    expect(screen.getByText("Chữ đang xoay nên được dựng thành kiểu “Hiện dần”.")).toBeInTheDocument();
    expect(screen.queryByText("Timeline lỗi")).not.toBeInTheDocument();
    expectNoBannedWords(container);
  });
});
