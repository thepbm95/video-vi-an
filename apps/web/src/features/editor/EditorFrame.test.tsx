import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import EditorFrame from "./EditorFrame";
import { GUIDE_SEEN_KEY } from "./editorText";

const open = () =>
  render(
    <EditorFrame
      title="Video thử"
      statusLabel="Chưa dựng"
      left={<p>Trái</p>}
      stage={<p>Sân khấu</p>}
      right={<p>Phải</p>}
      initialMode="full"
    />
  );

describe("EditorFrame: thẻ hướng dẫn lần đầu (H3)", () => {
  beforeEach(() => window.localStorage.clear());

  it("lần đầu vào có thẻ Bước 1/3; bấm Bỏ qua thì tắt và lần mở sau không hiện", () => {
    const first = open();
    const card = screen.getByRole("region", { name: "Hướng dẫn lần đầu" });
    expect(card).toHaveTextContent("Bước 1/3");
    fireEvent.click(screen.getByRole("button", { name: "Bỏ qua hướng dẫn" }));
    expect(screen.queryByRole("region", { name: "Hướng dẫn lần đầu" })).toBeNull();
    expect(window.localStorage.getItem(GUIDE_SEEN_KEY)).toBe("1");
    first.unmount();
    open();
    expect(screen.queryByRole("region", { name: "Hướng dẫn lần đầu" })).toBeNull();
  });
});

describe("EditorFrame: thẻ hướng dẫn theo bước thật (H3, sửa)", () => {
  beforeEach(() => window.localStorage.clear());

  const frame = (guideStep: number) => (
    <EditorFrame
      title="Video thử"
      statusLabel="Chưa dựng"
      guideStep={guideStep}
      left={<p>Trái</p>}
      stage={<p>Sân khấu</p>}
      right={<p>Phải</p>}
      initialMode="full"
    />
  );
  const cardRegion = () => screen.queryByRole("region", { name: "Hướng dẫn lần đầu" });

  it("lần đầu vào ở bước 3 thì thẻ hiện Bước 3/3, khớp với nút trên thanh", () => {
    render(frame(3));
    // Thẻ đang mở thì nút trên thanh là "Ẩn hướng dẫn" (U-polish mục 20); đóng thẻ rồi mới lại là "Hướng dẫn · bước 3/3".
    expect(screen.getByRole("button", { name: "Ẩn hướng dẫn" })).toHaveTextContent("Ẩn hướng dẫn");
    expect(cardRegion()).toHaveTextContent("Bước 3/3");
    fireEvent.click(screen.getByRole("button", { name: "Bỏ qua hướng dẫn" }));
    expect(screen.getByRole("button", { name: "Hiện hướng dẫn" })).toHaveTextContent("Hướng dẫn · bước 3/3");
  });

  it("thẻ đang mở thì đổi theo guideStep khi trạng thái đổi bước", () => {
    const { rerender } = render(frame(1));
    expect(cardRegion()).toHaveTextContent("Bước 1/3");
    rerender(frame(2));
    expect(cardRegion()).toHaveTextContent("Bước 2/3");
  });

  it("Bỏ qua rồi bấm 'Hướng dẫn · bước n/3' trên thanh thì thẻ mở lại đúng bước n (không theo bước Tiếp đã bấm)", () => {
    render(frame(1));
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục hướng dẫn" }));
    expect(cardRegion()).toHaveTextContent("Bước 2/3");
    fireEvent.click(screen.getByRole("button", { name: "Bỏ qua hướng dẫn" }));
    expect(cardRegion()).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Hiện hướng dẫn" }));
    expect(cardRegion()).toHaveTextContent("Bước 1/3");
  });

  it("đã bỏ qua từ trước thì không tự hiện lại, nhưng nút trên thanh mở được thẻ ở bước hiện tại", () => {
    const first = render(frame(1));
    fireEvent.click(screen.getByRole("button", { name: "Bỏ qua hướng dẫn" }));
    first.unmount();
    render(frame(3));
    expect(cardRegion()).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Hiện hướng dẫn" }));
    expect(cardRegion()).toHaveTextContent("Bước 3/3");
  });
});

describe("EditorFrame: bố cục thân (U-polish mục 3 và chế độ Đơn giản)", () => {
  beforeEach(() => window.localStorage.setItem(GUIDE_SEEN_KEY, "1"));
  const main = () => screen.getByRole("main", { hidden: true }) as HTMLElement;

  it("Đầy đủ: cột trái 300px, khung giữa co giãn, cột phải 420px", () => {
    open();
    expect(main().className).toContain("grid-cols-[300px_minmax(0,1fr)_420px]");
    expect(main().dataset.mode).toBe("full");
  });

  it("Đơn giản: cụm 'khung 9:16 + cột phải 420px' gom vào giữa (justify-center, cách 24px), vẫn toàn màn (không max-w 1100)", () => {
    render(<EditorFrame title="Video thử" statusLabel="Chưa dựng" left={<p>Trái</p>} stage={<p>Sân khấu</p>} right={<p>Phải</p>} initialMode="simple" />);
    expect(main().className).toContain("grid-cols-[auto_420px]");
    expect(main().className).toContain("justify-center");
    expect(main().className).toContain("gap-6");
    expect(main().className).not.toContain("max-w-[1100px]");
    expect(screen.queryByRole("complementary", { name: "Cột trái" })).toBeNull();
  });

  it("thân của màn con mang data-mode để màn con tự gom cụm theo chế độ", () => {
    render(<EditorFrame title="Video thử" statusLabel="Chưa dựng" left={<p>Trái</p>} stage={<p>Sân khấu</p>} right={<p>Phải</p>} body={<p>Thân</p>} initialMode="simple" />);
    expect(main().dataset.mode).toBe("simple");
    expect(main().className).toContain("group/body");
  });
});

describe("EditorFrame: cột phải là một thẻ cao hết thân (thiết kế v3)", () => {
  it("cột phải cao theo nội dung, tự cuộn, nền panel, viền mảnh, bo 14px, đệm 14px", () => {
    open();
    const right = screen.getByRole("complementary", { name: "Cột phải" });
    // Cột phải cao theo nội dung (không kéo dài trống), không quá cao thân, tự cuộn bên trong (U-polish mục 3).
    expect(right).toHaveClass("h-auto", "max-h-full", "min-h-0", "self-start", "overflow-y-auto", "bg-ed-panel", "border", "border-ed-line", "rounded-[14px]", "p-3.5");
  });

  it("cột trái vẫn là các khối rời, không bọc thẻ", () => {
    open();
    const left = screen.getByRole("complementary", { name: "Cột trái" });
    expect(left).not.toHaveClass("bg-ed-panel");
  });
});

describe("EditorFrame: khung `body` thay thân ba cột (U13)", () => {
  const withBody = () =>
    render(
      <EditorFrame
        title="Video thử"
        statusLabel="Chưa dựng"
        left={<p>Trái</p>}
        stage={<p>Sân khấu</p>}
        right={<p>Phải</p>}
        body={<p>Màn con</p>}
        strip={<p>Dải cảnh</p>}
        footer={<p>Chân màn</p>}
        initialMode="full"
      />
    );

  it("có body: chỉ còn một khung cuộn, không có cột trái, sân khấu, cột phải", () => {
    withBody();
    const body = screen.getByRole("main", { name: "Nội dung màn con" });
    expect(body).toHaveTextContent("Màn con");
    expect(body).toHaveClass("min-h-0", "flex-1", "overflow-auto");
    expect(screen.queryByText("Trái")).not.toBeInTheDocument();
    expect(screen.queryByText("Sân khấu")).not.toBeInTheDocument();
    expect(screen.queryByText("Phải")).not.toBeInTheDocument();
  });

  it("thanh trên, dải cảnh và chân màn vẫn còn", () => {
    withBody();
    expect(screen.getByRole("banner")).toBeInTheDocument();
    expect(screen.getByText("Dải cảnh")).toBeInTheDocument();
    expect(screen.getByText("Chân màn")).toBeInTheDocument();
  });

  it("không có body: giữ nguyên ba cột", () => {
    open();
    expect(screen.queryByRole("main", { name: "Nội dung màn con" })).not.toBeInTheDocument();
    expect(screen.getByText("Sân khấu")).toBeInTheDocument();
  });
});
