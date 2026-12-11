import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import MenuSection from "./MenuSection";
import * as api from "@/lib/api";
import type { MenuItemOut, SnapshotOut } from "@/lib/api";

vi.mock("@/lib/api");

const items: MenuItemOut[] = [
  { id: "i1", canonical_name: "Bún chả Hà Nội", aliases: ["bun cha"], status: "verified", evidence_ref: "menu-1" },
  { id: "i2", canonical_name: "Nem rán", aliases: [], status: "verified", evidence_ref: "menu-1" },
  { id: "i3", canonical_name: "Phở cuốn", aliases: ["pho cuon"], status: "verified", evidence_ref: "menu-1" },
];

const snapshot = {
  id: "snap-9",
  source_url: "owner-menu:vian-menu.json",
  status: "approved",
  item_count: 3,
} as unknown as SnapshotOut;

function menuFile(name = "vian-menu.json", type = "application/json") {
  return new File(['{"items":[]}'], name, { type });
}

function pick(file: File) {
  fireEvent.change(screen.getByLabelText(/tệp thực đơn/i), { target: { files: [file] } });
}

describe("MenuSection (nhập thực đơn, danh sách món)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getMenuItems).mockResolvedValue(items);
  });

  it("nói rõ đây là nhập và duyệt trong một bước và ghi tên người đang đăng nhập", async () => {
    render(<MenuSection reviewerName="Nhan vien A" />);
    await screen.findByText(/3 món/i);
    expect(screen.getByText(/nhập và duyệt trong một bước/i)).toBeInTheDocument();
    expect(screen.getByText(/nhan vien a/i)).toBeInTheDocument();
  });

  it("chưa chọn file hoặc file không phải JSON -> không gọi API", async () => {
    render(<MenuSection />);
    await screen.findByText(/3 món/i);

    fireEvent.click(screen.getByRole("button", { name: /nhập và duyệt thực đơn/i }));
    expect(await screen.findByText(/chọn tệp thực đơn/i)).toBeInTheDocument();

    pick(menuFile("menu.xlsx", "application/vnd.ms-excel"));
    fireEvent.click(screen.getByRole("button", { name: /nhập và duyệt thực đơn/i }));
    expect(await screen.findByText(/không phải tệp thực đơn/i)).toBeInTheDocument();

    expect(screen.queryByRole("button", { name: /^xác nhận nhập/i })).not.toBeInTheDocument();
    expect(api.importMenuFile).not.toHaveBeenCalled();
  });

  it("bắt xác nhận trước khi gửi; hủy thì không gọi API; xác nhận thì gọi và tải lại danh sách", async () => {
    vi.mocked(api.importMenuFile).mockResolvedValue(snapshot);
    render(<MenuSection />);
    await screen.findByText(/3 món/i);

    const file = menuFile();
    pick(file);
    fireEvent.click(screen.getByRole("button", { name: /nhập và duyệt thực đơn/i }));

    expect(screen.getByText(/thực đơn trong tệp sẽ trở thành thực đơn đã duyệt ngay/i)).toBeInTheDocument();
    expect(api.importMenuFile).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /hủy/i }));
    expect(api.importMenuFile).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /nhập và duyệt thực đơn/i }));
    fireEvent.click(screen.getByRole("button", { name: /^xác nhận nhập và duyệt$/i }));

    await waitFor(() => expect(api.importMenuFile).toHaveBeenCalledWith(file));
    expect(await screen.findByText(/đã nhập và duyệt thực đơn/i)).toBeInTheDocument();
    await waitFor(() => expect(api.getMenuItems).toHaveBeenCalledTimes(2));
  });

  it("lỗi từ server khi nhập được hiện nguyên văn", async () => {
    vi.mocked(api.importMenuFile).mockRejectedValue(
      Object.assign(new Error("Tệp thực đơn chưa được chủ quán duyệt"), { status: 409, code: "menu_refused" })
    );
    render(<MenuSection />);
    await screen.findByText(/3 món/i);

    pick(menuFile());
    fireEvent.click(screen.getByRole("button", { name: /nhập và duyệt thực đơn/i }));
    fireEvent.click(screen.getByRole("button", { name: /^xác nhận nhập và duyệt$/i }));

    expect(await screen.findByText(/chưa được chủ quán duyệt/i)).toBeInTheDocument();
    expect(screen.queryByText(/đã nhập và duyệt thực đơn/i)).not.toBeInTheDocument();
  });

  it("danh sách món có ô tìm (không phân biệt dấu, tìm cả tên gọi khác)", async () => {
    render(<MenuSection />);
    await screen.findByText(/3 món/i);
    expect(screen.getByText(/3 món/i)).toBeInTheDocument();

    const search = screen.getByRole("searchbox", { name: /tìm món/i });
    fireEvent.change(search, { target: { value: "pho" } });
    expect(screen.getByText("Phở cuốn")).toBeInTheDocument();
    expect(screen.queryByText("Bún chả Hà Nội")).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: "bun cha" } });
    expect(screen.getByText("Bún chả Hà Nội")).toBeInTheDocument();
    expect(screen.queryByText("Nem rán")).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: "sushi" } });
    expect(screen.getByText(/không có món nào khớp/i)).toBeInTheDocument();
  });

  it("chưa có thực đơn đã duyệt: hướng dẫn nhập tệp, không phải lỗi", async () => {
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    render(<MenuSection />);
    expect(await screen.findByText(/chưa có thực đơn đã duyệt/i)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("mặc định thu gọn: chỉ hiện số món và nút mở, bấm mở thì thấy danh sách", async () => {
    render(<MenuSection reviewerName="Nhan vien A" />);
    await screen.findByText(/3 món/i);
    expect(screen.queryByText("Bún chả Hà Nội")).not.toBeInTheDocument();

    const toggle = screen.getByRole("button", { name: /mở danh sách món/i });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);

    expect(await screen.findByText("Bún chả Hà Nội")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /thu gọn danh sách/i })).toHaveAttribute("aria-expanded", "true");
  });

  it("khi mở danh sách, món được gom theo chữ cái đầu (B, N, P)", async () => {
    render(<MenuSection />);
    await screen.findByText(/3 món/i);
    fireEvent.click(screen.getByRole("button", { name: /mở danh sách món/i }));

    for (const letter of ["B", "N", "P"]) {
      expect(screen.getByRole("heading", { name: letter })).toBeInTheDocument();
    }
  });

  it("tìm món hiện kết quả ngay cả khi đang thu gọn, và xoá từ khoá thì thu gọn lại", async () => {
    render(<MenuSection />);
    await screen.findByText(/3 món/i);
    const search = screen.getByRole("searchbox", { name: /tìm món/i });

    fireEvent.change(search, { target: { value: "pho" } });
    expect(screen.getByText("Phở cuốn")).toBeInTheDocument();
    expect(screen.queryByText("Bún chả Hà Nội")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "P" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "B" })).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: "" } });
    expect(screen.queryByText("Phở cuốn")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /mở danh sách món/i })).toBeInTheDocument();
  });

});
