import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SourcePicker, { INITIAL_SOURCE, sourcePayload, sourceReady, type SourceState } from "./SourcePicker";
import * as api from "@/lib/api";

vi.mock("@/lib/api");

describe("SourcePicker: dữ liệu gửi đi", () => {
  it("mỗi lựa chọn gửi đúng phần nguồn clip", () => {
    expect(sourcePayload(INITIAL_SOURCE)).toEqual({});
    expect(sourcePayload({ ...INITIAL_SOURCE, choice: "new" })).toEqual({ source_scope: { mode: "new", days: 14 } });
    expect(sourcePayload({ ...INITIAL_SOURCE, choice: "mixed", days: 30 })).toEqual({ source_scope: { mode: "mixed", days: 30 } });
    expect(
      sourcePayload({ ...INITIAL_SOURCE, choice: "pick", picked: [{ id: "s2", name: "B" }, { id: "s1", name: "A" }] })
    ).toEqual({ source_scope: { mode: "pick", source_ids: ["s2", "s1"] } });
    expect(sourcePayload({ ...INITIAL_SOURCE, choice: "prefix", prefix: " cha-ca " })).toEqual({ source_caption_prefix: "cha-ca" });
  });

  it("Tự chọn clip chỉ sẵn sàng khi đã chọn ít nhất một clip", () => {
    expect(sourceReady(INITIAL_SOURCE)).toBe(true);
    expect(sourceReady({ ...INITIAL_SOURCE, choice: "pick" })).toBe(false);
    expect(sourceReady({ ...INITIAL_SOURCE, choice: "pick", picked: [{ id: "s1", name: "A" }] })).toBe(true);
  });
});

function Harness() {
  const [value, setValue] = useState<SourceState>({ ...INITIAL_SOURCE, choice: "pick" });
  return <SourcePicker value={value} onChange={setValue} />;
}

describe("SourcePicker: hộp Tự chọn clip", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getSources).mockResolvedValue({ items: [], total: 0, limit: 200, offset: 0 });
  });

  it("đóng hộp (Escape, Huỷ hay Xong) thì con trỏ quay về nút Chọn clip", async () => {
    render(<Harness />);
    const open = screen.getByRole("button", { name: "Chọn clip" });
    for (const close of [
      (d: HTMLElement) => fireEvent.keyDown(d, { key: "Escape" }),
      (d: HTMLElement) => fireEvent.click(within(d).getByRole("button", { name: "Huỷ" })),
      (d: HTMLElement) => fireEvent.click(within(d).getByRole("button", { name: "Xong" })),
    ]) {
      fireEvent.click(open);
      const dialog = await screen.findByRole("dialog", { name: "Tự chọn clip" });
      await within(dialog).findByText(/Chưa có clip nào xử lý xong/);
      expect(dialog.contains(document.activeElement)).toBe(true);
      close(dialog);
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(open).toHaveFocus();
    }
  });

  it("chưa chọn clip nào: không lặp lại câu 'Chưa chọn clip nào.' (lý do đã nằm dưới nút Lên ý tưởng)", () => {
    render(<Harness />);
    expect(screen.queryByText("Chưa chọn clip nào.")).toBeNull();
    expect(screen.getByRole("button", { name: "Chọn clip" })).toBeInTheDocument();
  });
});
