import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import TransitionPopover from "./TransitionPopover";
import { optionsFixture } from "./transitionFixtures";

const LIST = ["dissolve", "zoom", "whip", "cut"];

function open(props: Partial<React.ComponentProps<typeof TransitionPopover>> = {}) {
  const onApply = vi.fn();
  const onCancel = vi.fn();
  const onRetry = vi.fn();
  const view = render(
    <TransitionPopover
      index={0}
      transitions={LIST}
      status="ready"
      data={optionsFixture()}
      pictureA={null}
      pictureB={null}
      busy={false}
      error={null}
      left={8}
      caret={40}
      onApply={onApply}
      onCancel={onCancel}
      onRetry={onRetry}
      {...props}
    />
  );
  return { ...view, onApply, onCancel, onRetry };
}

const option = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}\\b`) });

describe("TransitionPopover: chọn kiểu chuyển cảnh theo kiểu video", () => {
  it("là hộp thoại có tiêu đề 'Chuyển từ cảnh 1 sang cảnh 2' và dòng 'Đang dùng'", () => {
    open();
    const dialog = screen.getByRole("dialog", { name: "Chuyển từ cảnh 1 sang cảnh 2" });
    expect(within(dialog).getByText("Đang dùng: Mờ chồng")).toBeInTheDocument();
  });

  it("liệt kê đúng các mục server trả, mỗi mục kèm tên và mô tả ngắn; mục đang dùng bấm sẵn", () => {
    const data = optionsFixture();
    data.transitions = data.transitions.filter((item) => ["cut", "dissolve", "spin", "whip"].includes(item.id));
    open({ data });
    const list = screen.getByRole("group", { name: "Các kiểu chuyển cảnh" });
    expect(within(list).getAllByRole("button")).toHaveLength(4);
    expect(within(list).getByText("Xoay tròn cảnh")).toBeInTheDocument();
    expect(within(list).getByText("Khung hình xoay tròn để lộ cảnh tiếp theo.")).toBeInTheDocument();
    expect(option("Mờ chồng")).toHaveAttribute("aria-pressed", "true");
    expect(option("Cắt thẳng")).toHaveAttribute("aria-pressed", "false");
  });

  it("dùng tên trong labels.ts chứ không dùng nhãn server; mã lạ dùng nhãn server", () => {
    const data = optionsFixture();
    data.transitions = [
      { id: "dissolve", label: "Nhãn khác của server", strong: false },
      { id: "kieu_la", label: "Kiểu mới", strong: true },
    ];
    open({ data });
    expect(screen.getByText("Mờ chồng", { selector: "span" })).toBeInTheDocument();
    expect(screen.queryByText("Nhãn khác của server")).not.toBeInTheDocument();
    expect(screen.getByText("Kiểu mới")).toBeInTheDocument();
  });

  it("tách 2 nhóm có tiêu đề: 'Chuyển cảnh nhẹ' rồi 'Chuyển cảnh mạnh (tối đa 2)'; mục mạnh không còn thẻ 'Mạnh' cạnh tên (U6-fix)", () => {
    open();
    const light = screen.getByRole("group", { name: "Chuyển cảnh nhẹ" });
    const strongGroup = screen.getByRole("group", { name: "Chuyển cảnh mạnh (tối đa 2)" });
    expect(within(light).getByText("Chuyển cảnh nhẹ")).toBeInTheDocument();
    expect(within(strongGroup).getByText("Chuyển cảnh mạnh (tối đa 2)")).toBeInTheDocument();
    expect(within(light).getByRole("button", { name: /^Cắt thẳng\b/ })).toBeInTheDocument();
    expect(within(light).getAllByRole("button")).toHaveLength(5);
    expect(within(light).queryByRole("button", { name: /^Xoay tròn cảnh\b/ })).not.toBeInTheDocument();
    expect(within(strongGroup).getByRole("button", { name: /^Xoay tròn cảnh\b/ })).toBeInTheDocument();
    expect(within(strongGroup).getAllByRole("button")).toHaveLength(20);
    expect(screen.queryByText("Mạnh")).not.toBeInTheDocument();
    // Nhóm nhẹ đứng trước nhóm mạnh.
    expect(light.compareDocumentPosition(strongGroup) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("chỉ có một nhóm thì không hiện tiêu đề nhóm rỗng", () => {
    const data = optionsFixture();
    data.transitions = data.transitions.filter((item) => !item.strong);
    open({ data });
    expect(screen.getByRole("group", { name: "Chuyển cảnh nhẹ" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /^Chuyển cảnh mạnh/ })).not.toBeInTheDocument();
  });

  it("danh sách nằm trong vùng cuộn: cao tối đa 360px, chừa chỗ thanh cuộn, viền trên dưới nhạt, thanh cuộn mảnh (U6-fix)", () => {
    open();
    const scroller = screen.getByRole("group", { name: "Các kiểu chuyển cảnh" });
    expect(scroller).toHaveClass("max-h-[360px]", "overflow-y-auto", "[scrollbar-gutter:stable]", "ed-scroll");
    expect(scroller.className).toContain("border-y");
    expect(scroller.className).toContain("border-[rgba(221,197,165,0.12)]");
  });

  it("mũi nhọn 12px dưới hộp, chỉ xuống như hình thoi (U6-fix)", () => {
    open();
    const caret = screen.getByTestId("popover-caret");
    expect(caret).toHaveClass("h-3", "w-3", "rotate-45", "-bottom-[7px]", "border-b", "border-r", "bg-ed-panel");
    expect(caret).toHaveStyle({ left: "40px" });
  });

  it("màu: dòng đếm #DDC5A5, cảnh báo #E0A84F, nút Áp dụng #9C5540 chữ trắng (U6-fix)", () => {
    open();
    fireEvent.click(option("Xoay tròn cảnh"));
    expect(screen.getByText(/Chuyển cảnh mạnh: 2\/2/)).toHaveClass("text-ed-accent");
    expect(screen.getByRole("alert")).toHaveClass("text-ed-warn");
    expect(screen.getByRole("button", { name: "Áp dụng" })).toHaveClass("bg-ed-primary", "text-white");
  });

  it("đếm mạnh x/2: 2 cảnh mạnh trong 4 cảnh, cảnh cuối không tính", () => {
    open();
    expect(screen.getByText(/Chuyển cảnh mạnh: 2\/2/)).toBeInTheDocument();
  });

  it("đủ 2 mà cảnh này đang nhẹ: có câu 'đổi cái này sẽ thay cái khác'", () => {
    open();
    expect(screen.getByText(/đổi cái này sẽ thay cái khác/)).toBeInTheDocument();
  });

  it("cảnh này đang mạnh thì không có câu thay cái khác", () => {
    open({ index: 1 });
    expect(screen.getByText("Chuyển cảnh mạnh: 2/2")).toBeInTheDocument();
    expect(screen.queryByText(/thay cái khác/)).not.toBeInTheDocument();
  });

  it("chọn mục mạnh khi đã đủ 2: cảnh báo hoán đổi nêu tên cái bị hạ và cảnh của nó", () => {
    open();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.click(option("Xoay tròn cảnh"));
    expect(option("Xoay tròn cảnh")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("Sẽ đổi “Vụt ngang nhoè” ở cảnh 3→4 thành Mờ chồng.");
  });

  it("chọn mục nhẹ thì không có cảnh báo", () => {
    open();
    fireEvent.click(option("Tối dần rồi sáng"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("Áp dụng gửi mã mục đang chọn; chưa đổi gì thì chỉ đóng", () => {
    const { onApply, onCancel } = open();
    fireEvent.click(screen.getByRole("button", { name: "Áp dụng" }));
    expect(onApply).not.toHaveBeenCalled();
    expect(onCancel).toHaveBeenCalledTimes(1);
    fireEvent.click(option("Quét sang trái"));
    fireEvent.click(screen.getByRole("button", { name: "Áp dụng" }));
    expect(onApply).toHaveBeenCalledWith("wipe_left");
  });

  it("Huỷ, nút × và phím Esc đều đóng mà không áp", () => {
    const { onApply, onCancel } = open();
    fireEvent.click(screen.getByRole("button", { name: "Huỷ" }));
    fireEvent.click(screen.getByRole("button", { name: "Đóng" }));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(3);
    expect(onApply).not.toHaveBeenCalled();
  });

  it("phím ← → trong hộp thoại không lọt ra ngoài để đổi cảnh", () => {
    const outside = vi.fn();
    document.addEventListener("keydown", outside);
    open();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "ArrowRight" });
    document.removeEventListener("keydown", outside);
    expect(outside).not.toHaveBeenCalled();
  });

  it("đang áp dụng: các nút bị khoá và Áp dụng đổi chữ", () => {
    open({ busy: true });
    expect(screen.getByRole("button", { name: "Đang áp dụng…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Huỷ" })).toBeDisabled();
  });

  it("báo lỗi áp dụng bằng chữ dễ hiểu", () => {
    open({ error: "Chưa đổi được chuyển cảnh. Bấm thử lại." });
    expect(screen.getByRole("alert")).toHaveTextContent("Chưa đổi được chuyển cảnh. Bấm thử lại.");
  });

  it("đang tải và tải lỗi (có nút Thử lại)", () => {
    const loading = open({ status: "loading", data: null });
    expect(screen.getByText("Đang tải các kiểu chuyển cảnh…")).toBeInTheDocument();
    loading.unmount();
    const failed = open({ status: "error", data: null });
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));
    expect(failed.onRetry).toHaveBeenCalledTimes(1);
  });

  it("xem trước bằng CSS: mỗi mục có khung hai hình và một hoạt ảnh riêng; ghi rõ là gần đúng", () => {
    const { container } = open({ pictureA: "asset-a", pictureB: "asset-b" });
    const previews = container.querySelectorAll("[data-preview]");
    expect(previews).toHaveLength(25);
    const animated = option("Quét sang trái").querySelector("[data-preview] [data-animated]") as HTMLElement;
    expect(animated.style.animation).toContain("pvwl");
    expect(container.querySelectorAll("img").length).toBeGreaterThanOrEqual(50);
    expect(screen.getByText("Hình xem trước chỉ gần đúng; video thật có thể khác một chút.")).toBeInTheDocument();
  });

  it("không có chữ kỹ thuật", () => {
    const { container } = open();
    fireEvent.click(option("Xoay tròn cảnh"));
    expectNoBannedWords(container);
  });
});
