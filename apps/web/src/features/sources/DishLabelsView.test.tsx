import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DishLabelsView from "./DishLabelsView";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getDishLabelSummary: vi.fn(),
    getDishClips: vi.fn(),
    getDishClipDetail: vi.fn(),
    confirmClipDish: vi.fn(),
    clearClipDish: vi.fn(),
    confirmSceneDish: vi.fn(),
    clearSceneDish: vi.fn(),
    confirmClipScenes: vi.fn(),
    getMenuItems: vi.fn(),
  };
});

const BUN = "Bún chả Hà Nội";
const NEM = "Nem rán";
const PHO = "Phở cuốn";

const menu = [
  { id: "m1", canonical_name: BUN, aliases: ["bun cha"], status: "verified", evidence_ref: null },
  { id: "m2", canonical_name: NEM, aliases: [], status: "verified", evidence_ref: null },
  { id: "m3", canonical_name: PHO, aliases: ["goi cuon"], status: "verified", evidence_ref: null },
] as api.MenuItemOut[];

const sug = (dish: string, sources: string[], scenes = 1, of = 1, snippet: string | null = null): api.DishSuggestionOut => ({
  dish,
  sources,
  scenes,
  of,
  snippet,
  confidence: 0.9,
});

const clip = (id: string, over: Partial<api.DishClipOut> = {}): api.DishClipOut => ({
  source_id: id,
  caption: `${id}.mp4`,
  scene_count: 4,
  scenes_labeled: 0,
  scene_overrides: 0,
  status: "todo",
  sample_frames: [1, 2, 3, 4].map((n) => ({ scene_id: `${id}-s${n}`, url: `/api/media/${id}-f${n}` })),
  label: null,
  suggestions: [],
  text_dishes: [],
  ...over,
});

const doneLabel = (dishes: string[], over: Partial<api.DishLabelOut> = {}): api.DishLabelOut => ({
  level: "clip",
  dishes,
  no_dish: false,
  confirmed_by: "Nhan vien A",
  confirmed_at: "2026-11-11T03:00:00Z",
  overrode_text: false,
  state: "fresh",
  ...over,
});

const page = (items: api.DishClipOut[], total = items.length, offset = 0): api.DishClipPage => ({ items, total, limit: 25, offset });
const summary = (over: Partial<api.DishLabelSummary> = {}): api.DishLabelSummary => ({
  clips_total: 135,
  clips_done: 87,
  clips_partial: 2,
  clips_todo: 46,
  clips_reconfirm: 3,
  scenes_covered: 300,
  scenes_total: 500,
  orphaned_labels: 0,
  ai_clips: 0,
  ...over,
});
const result = (c: api.DishClipOut, scenes: api.DishSceneOut[] = [], affected = 0): api.DishLabelResult => ({
  clip: c,
  scenes,
  affected_drafts: affected,
});
const scene = (id: string, over: Partial<api.DishSceneOut> = {}): api.DishSceneOut => ({
  scene_id: id,
  start_ms: 0,
  end_ms: 2000,
  keyframe_urls: [`/api/media/${id}-k1`],
  text: "",
  origin: "none",
  label: null,
  suggestions: [],
  text_dishes: [],
  ...over,
});
const apiError = (status: number, code: string, message: string) => new api.ApiError(status, message, code, code);

const row = (id: string) => document.querySelector<HTMLElement>(`[data-testid="clip-row"][data-source-id="${id}"]`)!;
const key = (k: string, target: Element | Document = document.body, init: KeyboardEventInit = {}) =>
  fireEvent.keyDown(target, { key: k, ...init });

const THREE = () => [
  clip("c1", { suggestions: [sug(BUN, ["text"])] }),
  clip("c2", { suggestions: [sug(NEM, ["text"])] }),
  clip("c3", { suggestions: [sug(PHO, ["text"])] }),
];

async function renderLoaded(items = THREE(), total = items.length) {
  vi.mocked(api.getDishClips).mockResolvedValue(page(items, total));
  const view = render(<DishLabelsView />);
  await screen.findAllByTestId("clip-row");
  return view;
}

describe("Xác nhận món", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getMenuItems).mockResolvedValue(menu);
    vi.mocked(api.getDishLabelSummary).mockResolvedValue(summary());
    vi.mocked(api.getDishClips).mockResolvedValue(page([]));
  });
  afterEach(() => vi.useRealTimers());

  describe("hiển thị", () => {
    it("có khung chờ khi đang tải, rồi hiện từng clip với ảnh lớn và tên file ở dưới", async () => {
      let release: (p: api.DishClipPage) => void = () => {};
      vi.mocked(api.getDishClips).mockReturnValue(new Promise((resolve) => (release = resolve)));
      const { container } = render(<DishLabelsView />);
      expect(screen.getByTestId("dish-skeleton")).toBeInTheDocument();
      expectNoBannedWords(container);
      await act(async () => release(page([clip("c1")])));
      expect(screen.queryByTestId("dish-skeleton")).not.toBeInTheDocument();
      const r = row("c1");
      expect(within(r).getAllByRole("img")).toHaveLength(4);
      expect(within(r).getAllByRole("img")[0]).toHaveAttribute("src", "/api/media/c1-f1");
      expect(within(r).getByText("c1.mp4")).toBeInTheDocument();
    });

    it("tóm tắt: đã xác nhận / còn / cần xác nhận lại", async () => {
      await renderLoaded();
      const bar = await screen.findByRole("region", { name: "Tiến độ xác nhận món" });
      expect(bar).toHaveTextContent("Đã xác nhận 87/135");
      expect(bar).toHaveTextContent("Còn 48");
      expect(bar).toHaveTextContent("Cần xác nhận lại 3");
    });

    it("nhãn thuộc món đã đổi tên hoặc bỏ khỏi menu được báo ở đầu trang", async () => {
      vi.mocked(api.getDishLabelSummary).mockResolvedValue(summary({ orphaned_labels: 2 }));
      await renderLoaded();
      expect(await screen.findByText(/2 nhãn thuộc món đã đổi tên hoặc bỏ khỏi menu/)).toBeInTheDocument();
    });

    it("gợi ý hiện món, lý do bằng lời thường và số cảnh ủng hộ", async () => {
      await renderLoaded([
        clip("c1", {
          suggestions: [sug(BUN, ["text"], 3, 8, "bún chả"), sug(NEM, ["filename"], 1, 8)],
          text_dishes: [BUN],
        }),
      ]);
      const r = row("c1");
      const chip1 = within(r).getByRole("button", { name: /^Chọn món Bún chả Hà Nội/ });
      expect(chip1).toHaveTextContent("chữ trên clip");
      expect(chip1).toHaveTextContent("3/8 cảnh");
      expect(within(r).getByRole("button", { name: /^Chọn món Nem rán/ })).toHaveTextContent("tên tệp");
    });

    it("lần đầu tải: gọi danh sách mọi clip, 25 clip một trang", async () => {
      await renderLoaded();
      expect(api.getDishClips).toHaveBeenCalledWith({ status: "all", q: "", limit: 25, offset: 0 });
    });

    it("không có chữ kỹ thuật trên màn hình", async () => {
      const { container } = await renderLoaded([
        clip("c1", { suggestions: [sug(BUN, ["text"], 2, 4)] }),
        clip("c2", { status: "done", label: doneLabel([NEM]) }),
        clip("c3", { status: "reconfirm", label: doneLabel([NEM], { state: "suspended", suspended_dishes: [NEM] }) }),
      ]);
      expectNoBannedWords(container);
    });
  });

  describe("chọn sẵn", () => {
    it("một gợi ý mạnh duy nhất được chọn sẵn nhưng chưa gửi gì", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"])] })]);
      expect(within(row("c1")).getByRole("button", { name: `Gỡ món ${BUN}` })).toBeInTheDocument();
      expect(api.confirmClipDish).not.toHaveBeenCalled();
    });

    it("hai gợi ý thì để trống", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"]), sug(NEM, ["text"])] })]);
      expect(within(row("c1")).queryByRole("button", { name: /^Gỡ món / })).not.toBeInTheDocument();
    });

    it("chỉ có gợi ý yếu thì để trống", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["filename"])] })]);
      expect(within(row("c1")).queryByRole("button", { name: /^Gỡ món / })).not.toBeInTheDocument();
    });
  });

  describe("bàn phím", () => {
    it("Enter xác nhận đúng một món rồi nhảy sang clip kế", async () => {
      await renderLoaded();
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([BUN]) })));
      expect(row("c1")).toHaveAttribute("data-focused", "true");
      key("Enter");
      await waitFor(() => expect(row("c2")).toHaveAttribute("data-focused", "true"));
      expect(api.confirmClipDish).toHaveBeenCalledTimes(1);
      expect(api.confirmClipDish).toHaveBeenCalledWith("c1", { dishes: [BUN], no_dish: false, override_text: false });
      expect(within(row("c1")).getByText(/Đã xác nhận/)).toBeInTheDocument();
      expect(api.getDishLabelSummary).toHaveBeenCalledTimes(2);
    });

    it("bấm nút Xác nhận cũng gửi như Enter", async () => {
      await renderLoaded();
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([BUN]) })));
      fireEvent.click(within(row("c1")).getByRole("button", { name: /xác nhận món cho clip c1\.mp4/i }));
      await waitFor(() => expect(api.confirmClipDish).toHaveBeenCalledWith("c1", { dishes: [BUN], no_dish: false, override_text: false }));
    });

    it("chưa chọn gì mà bấm Enter thì nhắc chọn món, không gửi gì", async () => {
      await renderLoaded([clip("c1")]);
      key("Enter");
      expect(await within(row("c1")).findByText(/hãy chọn món hoặc “Không phải món ăn”/i)).toBeInTheDocument();
      expect(api.confirmClipDish).not.toHaveBeenCalled();
    });

    it("“Không phải món ăn” gửi dishes rỗng và no_dish", async () => {
      await renderLoaded([clip("c1"), clip("c2")]);
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([], { no_dish: true }) })));
      fireEvent.click(within(row("c1")).getByRole("button", { name: /không phải món ăn.*c1\.mp4/i }));
      key("Enter");
      await waitFor(() => expect(api.confirmClipDish).toHaveBeenCalledWith("c1", { dishes: [], no_dish: true, override_text: false }));
    });

    it("phím n bật tắt “Không phải món ăn”", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"])] })]);
      const toggle = within(row("c1")).getByRole("button", { name: /không phải món ăn.*c1\.mp4/i });
      expect(toggle).toHaveAttribute("aria-pressed", "false");
      key("n");
      expect(toggle).toHaveAttribute("aria-pressed", "true");
      expect(within(row("c1")).queryByRole("button", { name: /^Gỡ món / })).not.toBeInTheDocument();
      key("n");
      expect(toggle).toHaveAttribute("aria-pressed", "false");
    });

    it("phím số nhận gợi ý thứ n cho clip đang chọn", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"]), sug(NEM, ["text"])] })]);
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([NEM]) })));
      key("2");
      expect(within(row("c1")).getByRole("button", { name: `Gỡ món ${NEM}` })).toBeInTheDocument();
      key("Enter");
      await waitFor(() => expect(api.confirmClipDish).toHaveBeenCalledWith("c1", { dishes: [NEM], no_dish: false, override_text: false }));
    });

    it("↓ ↑ j k đổi clip đang chọn", async () => {
      await renderLoaded();
      key("ArrowDown");
      expect(row("c2")).toHaveAttribute("data-focused", "true");
      key("j");
      expect(row("c3")).toHaveAttribute("data-focused", "true");
      key("j");
      expect(row("c3")).toHaveAttribute("data-focused", "true");
      key("k");
      expect(row("c2")).toHaveAttribute("data-focused", "true");
      key("ArrowUp");
      expect(row("c1")).toHaveAttribute("data-focused", "true");
    });

    it("phím tắt không chạy khi đang gõ trong ô chọn món", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"]), sug(NEM, ["text"])] }), clip("c2")]);
      const box = within(row("c1")).getByRole("combobox");
      act(() => box.focus());
      for (const k of ["1", "n", "u", "j", "ArrowDown"]) key(k, box);
      fireEvent.change(box, { target: { value: "bun" } });
      expect(within(row("c1")).queryByRole("button", { name: /^Gỡ món / })).not.toBeInTheDocument();
      expect(within(row("c1")).getByRole("button", { name: /không phải món ăn.*c1\.mp4/i })).toHaveAttribute("aria-pressed", "false");
      expect(row("c1")).toHaveAttribute("data-focused", "true");
      expect(api.confirmClipDish).not.toHaveBeenCalled();
    });

    it("phím tắt cũng không chạy khi đang gõ trong ô tìm clip", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"]), sug(NEM, ["text"])] })]);
      const search = screen.getByRole("searchbox", { name: /tìm clip/i });
      key("1", search);
      expect(within(row("c1")).queryByRole("button", { name: /^Gỡ món / })).not.toBeInTheDocument();
    });

    it("Ctrl hoặc Alt đi kèm thì không phải phím tắt", async () => {
      await renderLoaded();
      key("j", document.body, { ctrlKey: true });
      expect(row("c1")).toHaveAttribute("data-focused", "true");
    });

    it("phím / đưa con trỏ vào ô chọn món; Esc trả về clip", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"]), sug(NEM, ["text"])] })]);
      const box = within(row("c1")).getByRole("combobox");
      key("/");
      expect(box).toHaveFocus();
      key("Escape", box);
      expect(box).not.toHaveFocus();
      expect(row("c1")).toHaveFocus();
    });

    it("u hoàn tác lần xác nhận cuối: gọi DELETE cùng clip và trả về đúng hàng đó", async () => {
      await renderLoaded();
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([BUN]) })));
      vi.mocked(api.clearClipDish).mockResolvedValue(result(clip("c1", { suggestions: [sug(BUN, ["text"])] })));
      key("Enter");
      await waitFor(() => expect(row("c2")).toHaveAttribute("data-focused", "true"));
      key("u");
      await waitFor(() => expect(api.clearClipDish).toHaveBeenCalledWith("c1"));
      await waitFor(() => expect(row("c1")).toHaveAttribute("data-focused", "true"));
      expect(within(row("c1")).queryByText(/Đã xác nhận/)).not.toBeInTheDocument();
    });

    it("u khi chưa xác nhận gì thì không làm gì", async () => {
      await renderLoaded();
      key("u");
      expect(api.clearClipDish).not.toHaveBeenCalled();
    });
  });

  describe("ô chọn món", () => {
    it("tìm không cần dấu và theo tên gọi khác; Enter chọn, Enter lần nữa xác nhận", async () => {
      await renderLoaded([clip("c1")]);
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([BUN]) })));
      const r = row("c1");
      const box = within(r).getByRole("combobox", { name: /chọn món cho clip c1\.mp4/i });
      fireEvent.change(box, { target: { value: "bun cha" } });
      const list = within(r).getByRole("listbox");
      expect(within(list).getByRole("option", { name: BUN })).toBeInTheDocument();
      expect(within(list).queryByRole("option", { name: NEM })).not.toBeInTheDocument();
      key("Enter", box);
      expect(within(r).getByRole("button", { name: `Gỡ món ${BUN}` })).toBeInTheDocument();
      expect(api.confirmClipDish).not.toHaveBeenCalled();
      key("Enter", box);
      await waitFor(() => expect(api.confirmClipDish).toHaveBeenCalledWith("c1", { dishes: [BUN], no_dish: false, override_text: false }));
    });

    it("tìm theo tên gọi khác (alias) cũng ra món", async () => {
      await renderLoaded([clip("c1")]);
      const r = row("c1");
      fireEvent.change(within(r).getByRole("combobox"), { target: { value: "GOI CUON" } });
      expect(within(r).getByRole("option", { name: PHO })).toBeInTheDocument();
    });

    it("gõ chữ có dấu vẫn khớp, và Backspace khi ô trống bỏ món vừa chọn", async () => {
      await renderLoaded([clip("c1")]);
      const r = row("c1");
      const box = within(r).getByRole("combobox");
      fireEvent.change(box, { target: { value: "Phở" } });
      fireEvent.click(within(r).getByRole("option", { name: PHO }));
      expect(within(r).getByRole("button", { name: `Gỡ món ${PHO}` })).toBeInTheDocument();
      key("Backspace", box);
      expect(within(r).queryByRole("button", { name: `Gỡ món ${PHO}` })).not.toBeInTheDocument();
    });

    it("mũi tên chọn dòng khác trong danh sách", async () => {
      await renderLoaded([clip("c1")]);
      const r = row("c1");
      const box = within(r).getByRole("combobox");
      fireEvent.change(box, { target: { value: "n" } });
      const options = within(r).getAllByRole("option");
      expect(options.length).toBeGreaterThan(1);
      key("ArrowDown", box);
      key("Enter", box);
      expect(within(r).getByRole("button", { name: `Gỡ món ${options[1].textContent}` })).toBeInTheDocument();
    });
  });

  describe("chữ trên clip ghi món khác", () => {
    const conflict = "Chữ trong clip ghi “Nem rán” nhưng bạn chọn món khác. Nếu chữ ghi sai, hãy bấm xác nhận thêm lần nữa.";

    it("lần đầu chỉ báo; lần xác nhận thứ hai mới gửi override_text", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["staff"])], text_dishes: [NEM] })]);
      vi.mocked(api.confirmClipDish)
        .mockRejectedValueOnce(apiError(409, "dish_label_text_conflict", conflict))
        .mockResolvedValueOnce(result(clip("c1", { status: "done", label: doneLabel([BUN], { overrode_text: true }) })));
      key("Enter");
      expect(await within(row("c1")).findByText(conflict)).toBeInTheDocument();
      expect(api.confirmClipDish).toHaveBeenCalledTimes(1);
      expect(vi.mocked(api.confirmClipDish).mock.calls[0][1].override_text).toBe(false);
      expect(within(row("c1")).getByRole("button", { name: /vẫn xác nhận bún chả hà nội/i })).toBeInTheDocument();
      key("Enter");
      await waitFor(() => expect(api.confirmClipDish).toHaveBeenCalledTimes(2));
      expect(api.confirmClipDish).toHaveBeenLastCalledWith("c1", { dishes: [BUN], no_dish: false, override_text: true });
      await waitFor(() => expect(within(row("c1")).getByText(/Đã xác nhận/)).toBeInTheDocument());
    });

    it("đổi lựa chọn thì phải hỏi lại từ đầu, không gửi override", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["staff"]), sug(NEM, ["filename"])] })]);
      vi.mocked(api.confirmClipDish).mockRejectedValueOnce(apiError(409, "dish_label_text_conflict", conflict));
      key("Enter");
      await within(row("c1")).findByText(conflict);
      key("2");
      expect(within(row("c1")).queryByText(conflict)).not.toBeInTheDocument();
      vi.mocked(api.confirmClipDish).mockResolvedValueOnce(result(clip("c1", { status: "done", label: doneLabel([NEM]) })));
      key("Enter");
      await waitFor(() => expect(api.confirmClipDish).toHaveBeenCalledTimes(2));
      expect(vi.mocked(api.confirmClipDish).mock.calls[1][1]).toEqual({ dishes: [NEM], no_dish: false, override_text: false });
    });

    it("lỗi khác không bao giờ gửi override: hiện lời máy chủ trên hàng và thử lại vẫn không override", async () => {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"])] })]);
      vi.mocked(api.confirmClipDish).mockRejectedValue(apiError(422, "dish_label_not_on_menu", "Món phải là món trong menu đã duyệt."));
      key("Enter");
      expect(await within(row("c1")).findByText("Món phải là món trong menu đã duyệt.")).toBeInTheDocument();
      expect(within(row("c1")).queryByRole("button", { name: /vẫn xác nhận/i })).not.toBeInTheDocument();
      key("Enter");
      await waitFor(() => expect(api.confirmClipDish).toHaveBeenCalledTimes(2));
      for (const call of vi.mocked(api.confirmClipDish).mock.calls) expect(call[1].override_text).toBe(false);
    });

    it("mất mạng: báo bằng lời thường trên hàng đó, các hàng khác không ảnh hưởng", async () => {
      await renderLoaded();
      vi.mocked(api.confirmClipDish).mockRejectedValue(new Error("Failed to fetch"));
      key("Enter");
      expect(await within(row("c1")).findByRole("alert")).toBeInTheDocument();
      expect(within(row("c2")).queryByRole("alert")).not.toBeInTheDocument();
      expect(row("c1")).toHaveAttribute("data-focused", "true");
    });
  });

  describe("sau khi lưu", () => {
    it("báo số kịch bản cần xem lại ngay trên hàng", async () => {
      await renderLoaded();
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([BUN]) }), [], 2));
      key("Enter");
      expect(await within(row("c1")).findByText("2 kịch bản đang dùng cảnh này sẽ cần xem lại")).toBeInTheDocument();
    });

    it("không báo gì khi không có kịch bản nào bị ảnh hưởng", async () => {
      await renderLoaded();
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([BUN]) }), [], 0));
      key("Enter");
      await waitFor(() => expect(row("c2")).toHaveAttribute("data-focused", "true"));
      expect(within(row("c1")).queryByText(/sẽ cần xem lại/)).not.toBeInTheDocument();
    });

    it("trong lúc đang lưu, nút bị khoá và Enter lần nữa không gửi thêm", async () => {
      await renderLoaded();
      let release: (r: api.DishLabelResult) => void = () => {};
      vi.mocked(api.confirmClipDish).mockReturnValue(new Promise((resolve) => (release = resolve)));
      key("Enter");
      key("Enter");
      expect(api.confirmClipDish).toHaveBeenCalledTimes(1);
      expect(within(row("c1")).getByRole("button", { name: /xác nhận món cho clip c1\.mp4/i })).toBeDisabled();
      await act(async () => release(result(clip("c1", { status: "done", label: doneLabel([BUN]) }))));
    });

    it("hết clip chưa xong trong trang thì tải trang kế và chọn clip đầu của trang đó", async () => {
      vi.mocked(api.getDishClips).mockResolvedValueOnce(page([clip("c1", { suggestions: [sug(BUN, ["text"])] })], 2));
      render(<DishLabelsView />);
      await screen.findAllByTestId("clip-row");
      vi.mocked(api.getDishClips).mockResolvedValueOnce(page([clip("c9", { suggestions: [sug(NEM, ["text"])] })], 2, 1));
      vi.mocked(api.confirmClipDish).mockResolvedValue(result(clip("c1", { status: "done", label: doneLabel([BUN]) })));
      key("Enter");
      await waitFor(() => expect(row("c9")).toBeTruthy());
      expect(api.getDishClips).toHaveBeenLastCalledWith({ status: "all", q: "", limit: 25, offset: 1 });
      await waitFor(() => expect(row("c9")).toHaveAttribute("data-focused", "true"));
    });

    it("trang đã xong hết mà còn trang sau: hiện “Đã xong trang này” và nút xem tiếp", async () => {
      await renderLoaded([clip("c1", { status: "done", label: doneLabel([BUN]) })], 3);
      expect(screen.getByText("Đã xong trang này")).toBeInTheDocument();
      vi.mocked(api.getDishClips).mockResolvedValueOnce(page([clip("c2"), clip("c3")], 3, 1));
      fireEvent.click(screen.getByRole("button", { name: /xem thêm clip/i }));
      await waitFor(() => expect(row("c3")).toBeTruthy());
      expect(api.getDishClips).toHaveBeenLastCalledWith({ status: "all", q: "", limit: 25, offset: 1 });
    });
  });

  describe("nhiều món: gắn từng cảnh", () => {
    const detail = (): api.DishClipDetail => ({
      clip: clip("c1"),
      scenes: [scene("s1", { text: "bún chả nem rán" }), scene("s2"), scene("s3")],
    });

    async function openGrid() {
      await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"]), sug(NEM, ["text"])] })]);
      vi.mocked(api.getDishClipDetail).mockResolvedValue(detail());
      const r = row("c1");
      const box = within(r).getByRole("combobox");
      for (const name of [BUN, NEM]) {
        fireEvent.change(box, { target: { value: name } });
        fireEvent.click(within(r).getByRole("option", { name }));
      }
      key("Enter", box);
      return screen.findByRole("region", { name: /gắn món cho từng cảnh/i });
    }

    it("chọn 2 món rồi Enter thì mở lưới cảnh, chưa lưu gì cả clip", async () => {
      const grid = await openGrid();
      expect(api.getDishClipDetail).toHaveBeenCalledWith("c1");
      expect(api.confirmClipDish).not.toHaveBeenCalled();
      expect(within(grid).getByText("bún chả nem rán")).toBeInTheDocument();
      expect(within(grid).getByRole("button", { name: `Cảnh 1: ${BUN}` })).toBeInTheDocument();
      expectNoBannedWords(grid);
    });

    it("lưu cả clip gửi một lần theo từng cảnh; cảnh chưa chọn thì không gửi", async () => {
      const grid = await openGrid();
      fireEvent.click(within(grid).getByRole("button", { name: `Cảnh 1: ${BUN}` }));
      fireEvent.click(within(grid).getByRole("button", { name: `Cảnh 2: ${NEM}` }));
      fireEvent.click(within(grid).getByRole("button", { name: /Cảnh 3: không phải món ăn/i }));
      vi.mocked(api.confirmClipScenes).mockResolvedValue(
        result(clip("c1", { status: "done", scenes_labeled: 3, scene_count: 3 }), [], 1)
      );
      fireEvent.click(within(grid).getByRole("button", { name: /lưu cả clip/i }));
      await waitFor(() => expect(api.confirmClipScenes).toHaveBeenCalledTimes(1));
      expect(api.confirmClipScenes).toHaveBeenCalledWith("c1", {
        items: [
          { scene_id: "s1", dishes: [BUN], no_dish: false },
          { scene_id: "s2", dishes: [NEM], no_dish: false },
          { scene_id: "s3", dishes: [], no_dish: true },
        ],
        override_text: false,
      });
      expect(await within(row("c1")).findByText("1 kịch bản đang dùng cảnh này sẽ cần xem lại")).toBeInTheDocument();
      expect(screen.queryByRole("region", { name: /gắn món cho từng cảnh/i })).not.toBeInTheDocument();
      expect(api.getDishLabelSummary).toHaveBeenCalledTimes(2);
    });

    it("chưa chọn cảnh nào thì không cho lưu", async () => {
      const grid = await openGrid();
      expect(within(grid).getByRole("button", { name: /lưu cả clip/i })).toBeDisabled();
    });

    it("một cảnh có thể mang hai món", async () => {
      const grid = await openGrid();
      fireEvent.click(within(grid).getByRole("button", { name: `Cảnh 1: ${BUN}` }));
      fireEvent.click(within(grid).getByRole("button", { name: `Cảnh 1: ${NEM}` }));
      vi.mocked(api.confirmClipScenes).mockResolvedValue(result(clip("c1", { status: "partial", scenes_labeled: 1 })));
      fireEvent.click(within(grid).getByRole("button", { name: /lưu cả clip/i }));
      await waitFor(() => expect(api.confirmClipScenes).toHaveBeenCalled());
      expect(vi.mocked(api.confirmClipScenes).mock.calls[0][1].items).toEqual([{ scene_id: "s1", dishes: [BUN, NEM], no_dish: false }]);
    });

    it("chữ trên clip ghi món khác: lưới cũng đòi xác nhận lần hai rồi mới gửi override", async () => {
      const grid = await openGrid();
      fireEvent.click(within(grid).getByRole("button", { name: `Cảnh 1: ${BUN}` }));
      const msg = "Chữ trong clip ghi “Phở cuốn” nhưng bạn chọn món khác. Nếu chữ ghi sai, hãy bấm xác nhận thêm lần nữa.";
      vi.mocked(api.confirmClipScenes)
        .mockRejectedValueOnce(apiError(409, "dish_label_text_conflict", msg))
        .mockResolvedValueOnce(result(clip("c1", { status: "partial" })));
      fireEvent.click(within(grid).getByRole("button", { name: /lưu cả clip/i }));
      expect(await within(grid).findByText(msg)).toBeInTheDocument();
      expect(vi.mocked(api.confirmClipScenes).mock.calls[0][1].override_text).toBe(false);
      fireEvent.click(await within(grid).findByRole("button", { name: /vẫn lưu cả clip/i }));
      await waitFor(() => expect(api.confirmClipScenes).toHaveBeenCalledTimes(2));
      expect(vi.mocked(api.confirmClipScenes).mock.calls[1][1].override_text).toBe(true);
    });

    it("nút Gắn từng cảnh mở lưới ngay cả khi chưa chọn món; “Theo clip” bỏ nhãn riêng của cảnh", async () => {
      await renderLoaded([clip("c1", { status: "partial", scenes_labeled: 1, scene_overrides: 1 })]);
      vi.mocked(api.getDishClipDetail).mockResolvedValue({
        clip: clip("c1"),
        scenes: [
          scene("s1", { origin: "scene", label: { ...doneLabel([BUN]), level: "scene" } }),
          scene("s2", { origin: "none" }),
        ],
      });
      fireEvent.click(within(row("c1")).getByRole("button", { name: /gắn từng cảnh.*c1\.mp4/i }));
      const grid = await screen.findByRole("region", { name: /gắn món cho từng cảnh/i });
      expect(within(grid).getByRole("button", { name: `Cảnh 1: ${BUN}` })).toHaveAttribute("aria-pressed", "true");
      fireEvent.click(within(grid).getByRole("button", { name: /Cảnh 1: theo clip/i }));
      vi.mocked(api.clearSceneDish).mockResolvedValue(result(clip("c1")));
      fireEvent.click(within(grid).getByRole("button", { name: /lưu cả clip/i }));
      await waitFor(() => expect(api.clearSceneDish).toHaveBeenCalledWith("s1"));
      expect(api.confirmClipScenes).not.toHaveBeenCalled();
    });

    it("u hoàn tác lần lưu theo cảnh bằng cách bỏ nhãn từng cảnh vừa lưu", async () => {
      const grid = await openGrid();
      fireEvent.click(within(grid).getByRole("button", { name: `Cảnh 1: ${BUN}` }));
      fireEvent.click(within(grid).getByRole("button", { name: `Cảnh 2: ${NEM}` }));
      vi.mocked(api.confirmClipScenes).mockResolvedValue(result(clip("c1", { status: "partial", scenes_labeled: 2 })));
      fireEvent.click(within(grid).getByRole("button", { name: /lưu cả clip/i }));
      await waitFor(() => expect(screen.queryByRole("region", { name: /gắn món cho từng cảnh/i })).not.toBeInTheDocument());
      vi.mocked(api.clearSceneDish).mockResolvedValue(result(clip("c1", { status: "todo" })));
      key("u");
      await waitFor(() => expect(api.clearSceneDish).toHaveBeenCalledTimes(2));
      expect(vi.mocked(api.clearSceneDish).mock.calls.map((c) => c[0])).toEqual(["s1", "s2"]);
    });
  });

  describe("lọc và tìm", () => {
    it("mỗi nút lọc gọi danh sách với đúng trạng thái", async () => {
      await renderLoaded();
      const cases: [RegExp, string][] = [
        [/^Chưa xác nhận/, "todo"],
        [/^Mới gắn một phần/, "partial"],
        [/^Cần xác nhận lại/, "reconfirm"],
        [/^Đã xác nhận/, "done"],
        [/^Tất cả/, "all"],
      ];
      for (const [name, status] of cases) {
        fireEvent.click(screen.getByRole("button", { name }));
        await waitFor(() => expect(api.getDishClips).toHaveBeenLastCalledWith({ status, q: "", limit: 25, offset: 0 }));
      }
    });

    it("lọc rỗng hiện “Không còn clip nào ở mục này”", async () => {
      await renderLoaded();
      vi.mocked(api.getDishClips).mockResolvedValue(page([]));
      fireEvent.click(screen.getByRole("button", { name: /^Chưa xác nhận/ }));
      expect(await screen.findByText("Không còn clip nào ở mục này")).toBeInTheDocument();
    });

    it("gõ vào ô tìm thì gọi danh sách với q", async () => {
      await renderLoaded();
      fireEvent.change(screen.getByRole("searchbox", { name: /tìm clip/i }), { target: { value: "bun cha" } });
      await waitFor(() => expect(api.getDishClips).toHaveBeenLastCalledWith({ status: "all", q: "bun cha", limit: 25, offset: 0 }));
    });

    it("đổi lọc thì danh sách mới thay hẳn danh sách cũ", async () => {
      await renderLoaded();
      vi.mocked(api.getDishClips).mockResolvedValue(page([clip("c7")]));
      fireEvent.click(screen.getByRole("button", { name: /^Đã xác nhận/ }));
      await waitFor(() => expect(row("c7")).toBeTruthy());
      expect(row("c1")).toBeNull();
    });
  });

  describe("hàng cần xác nhận lại", () => {
    it("nhân viên báo sai: nói rõ món và không chọn sẵn", async () => {
      await renderLoaded([
        clip("c1", {
          status: "reconfirm",
          suggestions: [sug(BUN, ["text"])],
          label: doneLabel([], { state: "suspended", suspended_dishes: [BUN] }),
        }),
      ]);
      const r = row("c1");
      expect(within(r).getByText(`Nhân viên báo không phải ${BUN}. Hãy xác nhận lại.`)).toBeInTheDocument();
      expect(r).toHaveAttribute("data-attention", "true");
      expect(within(r).queryByRole("button", { name: /^Gỡ món / })).not.toBeInTheDocument();
    });

    it("món không còn trong menu", async () => {
      await renderLoaded([clip("c1", { status: "reconfirm", label: doneLabel([], { state: "orphaned", orphaned_dishes: ["Phở cũ"] }) })]);
      expect(within(row("c1")).getByText("Món không còn trong menu. Hãy xác nhận lại.")).toBeInTheDocument();
      expect(row("c1")).toHaveAttribute("data-attention", "true");
    });

    it("hàng đã xác nhận hiện món, người xác nhận, và có thể chọn lại", async () => {
      await renderLoaded([clip("c1", { status: "done", label: doneLabel([BUN]) })]);
      const r = row("c1");
      expect(within(r).getByText(/Đã xác nhận/)).toBeInTheDocument();
      expect(within(r).getByText(/Nhan vien A/)).toBeInTheDocument();
      expect(within(r).getByRole("button", { name: `Gỡ món ${BUN}` })).toBeInTheDocument();
    });
  });

  describe("lỗi khi tải", () => {
    it("chưa có menu đã duyệt: nói rõ và dẫn tới trang Cài đặt", async () => {
      vi.mocked(api.getDishClips).mockRejectedValue(
        apiError(409, "brand_menu_missing", "Chưa có thực đơn đã duyệt.")
      );
      const { container } = render(<DishLabelsView />);
      const link = await screen.findByRole("link", { name: /cài đặt/i });
      expect(link).toHaveAttribute("href", "/settings#menu");
      expect(screen.getByText(/chưa có menu đã duyệt/i)).toBeInTheDocument();
      expect(screen.queryByTestId("clip-row")).not.toBeInTheDocument();
      expectNoBannedWords(container);
    });

    it("lỗi khác: báo bằng lời thường và có nút thử lại", async () => {
      vi.mocked(api.getDishClips).mockRejectedValueOnce(new Error("Failed to fetch"));
      render(<DishLabelsView />);
      expect(await screen.findByRole("alert")).toBeInTheDocument();
      vi.mocked(api.getDishClips).mockResolvedValue(page([clip("c1")]));
      fireEvent.click(screen.getByRole("button", { name: /thử lại/i }));
      await waitFor(() => expect(row("c1")).toBeTruthy());
    });
  });

  it("nút trên mỗi hàng có tên kèm tên file để đọc bằng bàn phím", async () => {
    await renderLoaded([clip("c1", { suggestions: [sug(BUN, ["text"])] })]);
    const r = row("c1");
    for (const name of [/xác nhận món cho clip c1\.mp4/i, /không phải món ăn.*c1\.mp4/i, /bỏ qua clip c1\.mp4/i, /gắn từng cảnh.*c1\.mp4/i]) {
      expect(within(r).getByRole("button", { name })).toBeInTheDocument();
    }
  });

  describe("clip do AI tạo", () => {
    it("dưới thanh tiến độ có dòng đếm clip do AI tạo, ẩn khi không có", async () => {
      vi.mocked(api.getDishLabelSummary).mockResolvedValue(summary({ ai_clips: 2 }));
      await renderLoaded([clip("c1")]);
      expect(await screen.findByText("2 clip do AI tạo không cần xác nhận món.")).toBeInTheDocument();
    });

    it("không có clip AI thì không hiện dòng đếm", async () => {
      await renderLoaded([clip("c1")]);
      expect(screen.queryByText(/clip do AI tạo/)).toBeNull();
    });
  });
});
