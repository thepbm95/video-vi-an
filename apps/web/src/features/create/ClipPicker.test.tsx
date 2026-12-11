import type { FormEvent } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ClipPicker from "./ClipPicker";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const source = (id: string, caption: string | null, over: Partial<api.SourceOut> = {}): api.SourceOut => ({
  id,
  platform: "manual",
  caption,
  source_quality: "original",
  import_status: "indexed",
  scene_count: 4,
  created_at: "2026-11-04T03:00:00Z",
  thumbnail_url: `/api/media/keyframe-${id}-1`,
  ...over,
});
const page = (items: api.SourceOut[]): api.SourcePage => ({ items, total: items.length, limit: 200, offset: 0 });
const dialog = () => screen.getByRole("dialog", { name: "Tự chọn clip" });

describe("ClipPicker (Tự chọn clip)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSources).mockResolvedValue(page([source("s1", "Chả cá lăng"), source("s2", "Phở bò"), source("s3", null)]));
  });

  it("chỉ lấy clip đã xử lý xong; mỗi clip có ảnh nhỏ, tên, ngày nhập, số cảnh", async () => {
    const { container } = render(<ClipPicker initial={[]} onDone={vi.fn()} onCancel={vi.fn()} />);
    expect(await within(dialog()).findByLabelText("Chả cá lăng")).toBeInTheDocument();
    expect(api.getSources).toHaveBeenCalledWith({ ready: true, limit: 200 });
    expect(within(dialog()).getByLabelText("Clip không tên")).toBeInTheDocument();
    expect(within(dialog()).getAllByText("Nhập 04/11 10:00 · 4 cảnh")).toHaveLength(3);
    expect(container.querySelector('img[src="/api/media/keyframe-s1-1"]')).not.toBeNull();
    expect(within(dialog()).getByText("Đã chọn 0 clip")).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("chọn nhiều, bỏ chọn, đếm số đã chọn; Xong trả đúng danh sách", async () => {
    const onDone = vi.fn();
    render(<ClipPicker initial={[]} onDone={onDone} onCancel={vi.fn()} />);
    fireEvent.click(await screen.findByLabelText("Chả cá lăng"));
    fireEvent.click(screen.getByLabelText("Phở bò"));
    expect(screen.getByText("Đã chọn 2 clip")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Chả cá lăng"));
    expect(screen.getByText("Đã chọn 1 clip")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Xong" }));
    expect(onDone).toHaveBeenCalledWith([{ id: "s2", name: "Phở bò" }]);
  });

  it("clip đã chọn trước đó vẫn được đánh dấu; Huỷ không đổi gì", async () => {
    const onCancel = vi.fn();
    const onDone = vi.fn();
    render(<ClipPicker initial={[{ id: "s3", name: "Clip không tên" }]} onDone={onDone} onCancel={onCancel} />);
    expect(await screen.findByLabelText("Clip không tên")).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    expect(onCancel).toHaveBeenCalled();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("tìm theo tên và lọc clip mới trong 14 ngày hỏi lại máy chủ", async () => {
    render(<ClipPicker initial={[]} onDone={vi.fn()} onCancel={vi.fn()} />);
    await screen.findByLabelText("Chả cá lăng");
    fireEvent.change(screen.getByLabelText("Tìm theo tên"), { target: { value: " lăng " } });
    await waitFor(() => expect(api.getSources).toHaveBeenLastCalledWith({ ready: true, limit: 200, q: "lăng" }));
    fireEvent.click(screen.getByLabelText("Chỉ clip mới trong 14 ngày"));
    await waitFor(() =>
      expect(api.getSources).toHaveBeenLastCalledWith({ ready: true, limit: 200, q: "lăng", newWithinDays: 14 })
    );
  });

  it("tối đa 50 clip: chọn đủ thì các ô còn lại khoá", async () => {
    const many = Array.from({ length: 51 }, (_, i) => source(`m${i}`, `Clip ${i}`));
    vi.mocked(api.getSources).mockResolvedValue(page(many));
    const initial = many.slice(0, 50).map((s) => ({ id: s.id, name: s.caption ?? "" }));
    render(<ClipPicker initial={initial} onDone={vi.fn()} onCancel={vi.fn()} />);
    expect(await screen.findByLabelText("Clip 50")).toBeDisabled();
    expect(screen.getByLabelText("Clip 0")).toBeEnabled();
    expect(screen.getByText("Đã chọn 50 clip · tối đa 50 clip")).toBeInTheDocument();
  });

  it("không tải được danh sách thì báo và cho Thử lại", async () => {
    vi.mocked(api.getSources).mockRejectedValueOnce(new Error("network"));
    render(<ClipPicker initial={[]} onDone={vi.fn()} onCancel={vi.fn()} />);
    expect(await screen.findByText("Chưa tải được danh sách clip.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    expect(await screen.findByLabelText("Phở bò")).toBeInTheDocument();
  });

  it("hộp nằm trong form bước ①: Enter ở bất kỳ ô nào không gửi form (không lên ý tưởng)", async () => {
    const onSubmit = vi.fn((e: FormEvent) => e.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <ClipPicker initial={[]} onDone={vi.fn()} onCancel={vi.fn()} />
      </form>
    );
    const box = await within(dialog()).findByLabelText("Chả cá lăng");
    // fireEvent returns false when the handler called preventDefault (no implicit submit).
    expect(fireEvent.keyDown(box, { key: "Enter" })).toBe(false);
    expect(fireEvent.keyDown(within(dialog()).getByLabelText("Chỉ clip mới trong 14 ngày"), { key: "Enter" })).toBe(false);
    expect(fireEvent.keyDown(within(dialog()).getByLabelText("Tìm theo tên"), { key: "Enter" })).toBe(false);
    // Buttons keep Enter (it presses them; they are type="button" and never submit).
    expect(fireEvent.keyDown(within(dialog()).getByRole("button", { name: "Xong" }), { key: "Enter" })).toBe(true);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("Escape đóng hộp như Huỷ, không đổi lựa chọn", async () => {
    const onCancel = vi.fn();
    const onDone = vi.fn();
    render(<ClipPicker initial={[{ id: "s2", name: "Phở bò" }]} onDone={onDone} onCancel={onCancel} />);
    fireEvent.click(await within(dialog()).findByLabelText("Chả cá lăng"));
    fireEvent.keyDown(within(dialog()).getByLabelText("Chả cá lăng"), { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onDone).not.toHaveBeenCalled();
  });

  it("Tab và Shift+Tab chỉ đi vòng trong hộp, không ra trang phía sau", async () => {
    render(<ClipPicker initial={[]} onDone={vi.fn()} onCancel={vi.fn()} />);
    await within(dialog()).findByLabelText("Chả cá lăng");
    const search = within(dialog()).getByLabelText("Tìm theo tên");
    const done = within(dialog()).getByRole("button", { name: "Xong" });
    done.focus();
    expect(fireEvent.keyDown(done, { key: "Tab" })).toBe(false);
    expect(search).toHaveFocus();
    expect(fireEvent.keyDown(search, { key: "Tab", shiftKey: true })).toBe(false);
    expect(done).toHaveFocus();
    // In the middle Tab moves as usual (the browser does it).
    const box = within(dialog()).getByLabelText("Phở bò");
    box.focus();
    expect(fireEvent.keyDown(box, { key: "Tab" })).toBe(true);
    expect(fireEvent.keyDown(box, { key: "Tab", shiftKey: true })).toBe(true);
  });

  it("Tab bỏ qua ô bị khoá khi tìm chỗ đầu/cuối vòng", async () => {
    const many = Array.from({ length: 50 }, (_, i) => ({ id: `p${i}`, name: `Clip ${i}` }));
    vi.mocked(api.getSources).mockResolvedValue(page([source("s1", "Chả cá lăng")]));
    render(<ClipPicker initial={many} onDone={vi.fn()} onCancel={vi.fn()} />);
    expect(await within(dialog()).findByLabelText("Chả cá lăng")).toBeDisabled();
    const search = within(dialog()).getByLabelText("Tìm theo tên");
    const done = within(dialog()).getByRole("button", { name: "Xong" });
    done.focus();
    fireEvent.keyDown(done, { key: "Tab" });
    expect(search).toHaveFocus();
  });

  it("mở hộp thì con trỏ vào ô tìm; lớp phủ nằm trên thanh đầu trang", async () => {
    const { container } = render(<ClipPicker initial={[]} onDone={vi.fn()} onCancel={vi.fn()} />);
    await within(dialog()).findByLabelText("Chả cá lăng");
    expect(within(dialog()).getByLabelText("Tìm theo tên")).toHaveFocus();
    // The page header is `sticky z-50`; the overlay must sit above it.
    expect((container.firstElementChild as HTMLElement).className).toMatch(/\bz-\[60\]/);
  });

  it("tải lại lỗi sau lần tải được: ẩn danh sách cũ, chỉ còn báo lỗi và Thử lại", async () => {
    render(<ClipPicker initial={[]} onDone={vi.fn()} onCancel={vi.fn()} />);
    expect(await within(dialog()).findByLabelText("Chả cá lăng")).toBeInTheDocument();
    vi.mocked(api.getSources).mockRejectedValueOnce(new Error("network"));
    fireEvent.click(within(dialog()).getByLabelText("Chỉ clip mới trong 14 ngày"));
    expect(await within(dialog()).findByText("Chưa tải được danh sách clip.")).toBeInTheDocument();
    expect(within(dialog()).queryByLabelText("Chả cá lăng")).toBeNull();
    expect(within(dialog()).queryByLabelText("Phở bò")).toBeNull();
    fireEvent.click(within(dialog()).getByRole("button", { name: "Thử lại" }));
    expect(await within(dialog()).findByLabelText("Phở bò")).toBeInTheDocument();
    expect(within(dialog()).queryByText("Chưa tải được danh sách clip.")).toBeNull();
  });

  it("chưa có clip nào xử lý xong thì nói rõ", async () => {
    vi.mocked(api.getSources).mockResolvedValue(page([]));
    render(<ClipPicker initial={[]} onDone={vi.fn()} onCancel={vi.fn()} />);
    expect(await screen.findByText("Chưa có clip nào xử lý xong. Vào Kho clip để nhập clip.")).toBeInTheDocument();
  });
});
