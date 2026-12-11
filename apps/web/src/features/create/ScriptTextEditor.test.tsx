import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ScriptTextEditor from "./ScriptTextEditor";
import * as api from "@/lib/api";
import { MENU_SETTINGS_HREF } from "@/lib/labels";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const saved = { id: "tl-1" } as api.TimelineDetail;
const base = {
  timelineId: "tl-1",
  hook: "Nóng hổi từng thìa",
  caption: "Phở bò thố đá Vị An",
  voiceover: { enabled: true, script: "Cơm nóng, canh ngọt." },
  locked: false,
};

describe("ScriptTextEditor: chỗ sửa chữ duy nhất trước khi dựng", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.editTimelineText).mockResolvedValue(saved);
  });

  it("hiện chữ hiện có với nhãn theo bảng thuật ngữ", () => {
    const { container } = render(<ScriptTextEditor {...base} onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Chữ mở đầu")).toHaveValue("Nóng hổi từng thìa");
    expect(screen.getByLabelText("Chú thích")).toHaveValue("Phở bò thố đá Vị An");
    expect(screen.getByLabelText("Lời đọc")).toHaveValue("Cơm nóng, canh ngọt.");
    expect(screen.getByRole("button", { name: "Lưu chữ" })).toBeDisabled();
    expectNoBannedWords(container);
  });

  it("chỉ gửi phần đã sửa (đã cắt khoảng trắng) qua editTimelineText", async () => {
    const onSaved = vi.fn();
    render(<ScriptTextEditor {...base} onSaved={onSaved} />);
    fireEvent.change(screen.getByLabelText("Chữ mở đầu"), { target: { value: "  Bí quyết phở 12 tiếng " } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    await waitFor(() => expect(api.editTimelineText).toHaveBeenCalledWith("tl-1", { hook: "Bí quyết phở 12 tiếng" }));
    expect(onSaved).toHaveBeenCalledWith(saved, { voiceover: false });
    expect(await screen.findByText("Đã lưu chữ.")).toBeInTheDocument();
  });

  it("sửa lời đọc thì gửi voiceover_script và báo cho trang biết lời đọc đã đổi", async () => {
    const onSaved = vi.fn();
    render(<ScriptTextEditor {...base} onSaved={onSaved} />);
    fireEvent.change(screen.getByLabelText("Lời đọc"), { target: { value: "Phở nóng, nước trong." } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    await waitFor(() =>
      expect(api.editTimelineText).toHaveBeenCalledWith("tl-1", { voiceover_script: "Phở nóng, nước trong." })
    );
    expect(onSaved).toHaveBeenCalledWith(saved, { voiceover: true });
    expect(await screen.findByText("Đã lưu. Lời đọc đã đổi nên hãy tải lại bản ghi âm mới.")).toBeInTheDocument();
  });

  it("không cho lưu chữ trống; lỗi tiếng Việt của máy chủ hiện nguyên văn", async () => {
    vi.mocked(api.editTimelineText).mockRejectedValue(new Error("Lời đọc tối đa 2 dòng."));
    render(<ScriptTextEditor {...base} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Lời đọc"), { target: { value: "   " } });
    expect(screen.getByRole("button", { name: "Lưu chữ" })).toBeDisabled();
    expect(screen.getByText("Không để trống chữ đã sửa.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Lời đọc"), { target: { value: "Một\nHai\nBa" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Lời đọc tối đa 2 dòng.");
  });

  it("nói trước giới hạn của Chữ mở đầu", () => {
    render(<ScriptTextEditor {...base} onSaved={vi.fn()} />);
    expect(screen.getByText("Tối đa 14 từ.")).toBeInTheDocument();
  });

  it("câu “Đã lưu chữ.” biến mất ngay khi sửa lại bất kỳ ô nào", async () => {
    render(<ScriptTextEditor {...base} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Chú thích"), { target: { value: "Phở bò Vị An" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    expect(await screen.findByText("Đã lưu chữ.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Chữ mở đầu"), { target: { value: "Nóng hổi" } });
    expect(screen.queryByText("Đã lưu chữ.")).not.toBeInTheDocument();
  });

  it("lỗi máy chủ có mã hook được nói bằng từ trong bảng thuật ngữ", async () => {
    vi.mocked(api.editTimelineText).mockRejectedValue(
      Object.assign(new Error("Câu hook có 20 từ; tối đa 14 từ."), { code: "hook_too_many_words" })
    );
    render(<ScriptTextEditor {...base} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Chữ mở đầu"), { target: { value: "Một hai ba" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Chữ mở đầu");
    expect(alert).not.toHaveTextContent(/hook/i);
  });

  it("kịch bản không có lời đọc thì không có ô Lời đọc", () => {
    render(<ScriptTextEditor {...base} voiceover={{ enabled: false, script: null }} onSaved={vi.fn()} />);
    expect(screen.queryByLabelText("Lời đọc")).toBeNull();
  });

  it("hideHook: ẩn ô Chữ mở đầu, vẫn sửa được chú thích", async () => {
    render(<ScriptTextEditor {...base} hideHook onSaved={vi.fn()} />);
    expect(screen.queryByLabelText("Chữ mở đầu")).toBeNull();
    fireEvent.change(screen.getByLabelText("Chú thích"), { target: { value: "Phở bò Vị An" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    await waitFor(() => expect(api.editTimelineText).toHaveBeenCalledWith("tl-1", { caption: "Phở bò Vị An" }));
  });

  it("video đã duyệt thì khoá sửa chữ", () => {
    render(<ScriptTextEditor {...base} locked onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Chữ mở đầu")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Lưu chữ" })).toBeDisabled();
    expect(screen.getByText("Video đã được duyệt nên không sửa chữ được nữa.")).toBeInTheDocument();
  });
});

describe("ScriptTextEditor: màu theo nơi dùng", () => {
  const OLD_PALETTE = /\b(?:slate|emerald|teal|amber|red|stone|sky|cyan|green|zinc|gray|orange)-\d{2,3}\b/;

  it("mặc định (màn tạo video) giữ nguyên màu cũ: thẻ slate, nút Lưu chữ emerald", () => {
    const { container } = render(<ScriptTextEditor {...base} onSaved={vi.fn()} />);
    expect(container.firstElementChild?.className).toContain("bg-slate-900");
    expect(screen.getByLabelText("Chú thích").className).toContain("bg-slate-950");
    expect(screen.getByRole("button", { name: "Lưu chữ" }).className).toContain("bg-emerald-600");
  });

  it("theme='editor': thẻ #201A17, ô nhập #2A221E viền ấm, nút Lưu chữ #9C5540 chữ trắng", () => {
    const { container } = render(<ScriptTextEditor {...base} theme="editor" onSaved={vi.fn()} />);
    expect(container.firstElementChild?.className).toContain("bg-[#201A17]");
    for (const name of ["Chữ mở đầu", "Chú thích", "Lời đọc"]) {
      const input = screen.getByLabelText(name);
      expect(input.className).toContain("bg-[#2A221E]");
      expect(input.className).toContain("border-[rgba(221,197,165,0.2)]");
    }
    const save = screen.getByRole("button", { name: "Lưu chữ" });
    expect(save.className).toContain("bg-[#9C5540]");
    expect(save.className).toContain("text-white");
    expect(container.innerHTML).not.toMatch(OLD_PALETTE);
  });

  it("theme='editor': mọi trạng thái (khoá, để trống, lỗi, đã lưu) cũng không còn màu Tailwind mặc định", async () => {
    vi.mocked(api.editTimelineText).mockRejectedValueOnce(new Error("Lời đọc tối đa 2 dòng."));
    const locked = render(<ScriptTextEditor {...base} theme="editor" locked onSaved={vi.fn()} />);
    expect(locked.container.innerHTML).not.toMatch(OLD_PALETTE);
    locked.unmount();

    const { container } = render(<ScriptTextEditor {...base} theme="editor" onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Lời đọc"), { target: { value: "   " } });
    expect(screen.getByText("Không để trống chữ đã sửa.")).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(OLD_PALETTE);
    fireEvent.change(screen.getByLabelText("Lời đọc"), { target: { value: "Một\nHai\nBa" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Lời đọc tối đa 2 dòng.");
    expect(container.innerHTML).not.toMatch(OLD_PALETTE);
    fireEvent.change(screen.getByLabelText("Lời đọc"), { target: { value: "Cơm nóng, canh ngọt." } });
    fireEvent.change(screen.getByLabelText("Chú thích"), { target: { value: "Phở bò Vị An" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    expect(await screen.findByText("Đã lưu chữ.")).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(OLD_PALETTE);
    expectNoBannedWords(container);
  });

  it("theme='editor': lỗi thiếu món vẫn có liên kết tới Cài đặt > Menu món", async () => {
    vi.mocked(api.editTimelineText).mockRejectedValueOnce(Object.assign(new Error("Thiếu menu."), { code: "brand_menu_missing" }));
    render(<ScriptTextEditor {...base} theme="editor" onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Chú thích"), { target: { value: "Bún chả Vị An" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu chữ" }));
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByRole("link")).toHaveAttribute("href", MENU_SETTINGS_HREF);
    expect(alert.innerHTML).not.toMatch(/\b(?:red|orange)-\d{2,3}\b/);
  });
});
