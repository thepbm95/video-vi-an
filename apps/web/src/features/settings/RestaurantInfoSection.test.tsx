import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RestaurantInfoSection from "./RestaurantInfoSection";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const BRANCHES = [
  { name: "Cơ sở 1", address: "12 Phố Huế" },
  { name: "Cơ sở 2", address: "45 Láng Hạ" },
  { name: "Cơ sở 3", address: "9 Trần Duy Hưng" },
];
const view = (over: Partial<api.RestaurantInfoView> = {}): api.RestaurantInfoView => ({
  saved: true,
  display_name: "Nhà hàng Vị An",
  branches: BRANCHES,
  hotline: "0912 345 678",
  invite: null,
  map_upload_id: null,
  map_url: null,
  updated_by: "Nguoi dung A",
  updated_at: "2026-11-07T03:00:00Z",
  max_card_branches: 2,
  ...over,
});
const EMPTY = view({ saved: false, display_name: "", branches: [], hotline: null, updated_by: null, updated_at: null });
const save = () => screen.getByRole("button", { name: "Lưu" });

describe("RestaurantInfoSection (Cài đặt > Thông tin nhà hàng)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getMediaUrl).mockImplementation((id: string) => id);
  });

  it("chưa nhập thì nói rõ video không có thẻ kết thúc; Lưu khoá khi thiếu tên hoặc cơ sở", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(EMPTY);
    const { container } = render(<RestaurantInfoSection />);
    expect(await screen.findByText("Chưa nhập thông tin: video sẽ không có thẻ kết thúc.")).toBeInTheDocument();
    expect(save()).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Tên hiển thị"), { target: { value: "Vị An" } });
    expect(save()).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Tên cơ sở 1"), { target: { value: "Cơ sở 1" } });
    fireEvent.change(screen.getByLabelText("Địa chỉ cơ sở 1"), { target: { value: "1 Phố Huế" } });
    expect(save()).toBeEnabled();
    expectNoBannedWords(container);
  });

  it("hiện thông tin đã lưu; xem trước chỉ 2 cơ sở đầu; Lưu gửi đúng dữ liệu", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(view());
    vi.mocked(api.saveRestaurantInfo).mockResolvedValue(view({ invite: "Ghé Vị An nhé!" }));
    render(<RestaurantInfoSection />);
    expect(await screen.findByDisplayValue("Nhà hàng Vị An")).toBeInTheDocument();
    const preview = screen.getByTestId("end-card-preview");
    expect(within(preview).getByText("Cơ sở 2: 45 Láng Hạ")).toBeInTheDocument();
    expect(within(preview).queryByText(/Cơ sở 3/)).toBeNull();
    expect(screen.getByText("Thẻ chỉ hiện 2 cơ sở đầu.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Lời mời/), { target: { value: " Ghé Vị An nhé! " } });
    fireEvent.click(save());
    await waitFor(() =>
      expect(api.saveRestaurantInfo).toHaveBeenCalledWith({
        display_name: "Nhà hàng Vị An",
        branches: BRANCHES,
        hotline: "0912 345 678",
        invite: "Ghé Vị An nhé!",
        map_upload_id: null,
      })
    );
    expect(await screen.findByText("Đã lưu thông tin nhà hàng.")).toBeInTheDocument();
  });

  it("thêm và bỏ cơ sở; dòng trống không được gửi", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(view({ branches: [BRANCHES[0]] }));
    vi.mocked(api.saveRestaurantInfo).mockResolvedValue(view({ branches: [BRANCHES[0]] }));
    render(<RestaurantInfoSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Thêm cơ sở" }));
    expect(screen.getByLabelText("Tên cơ sở 2")).toHaveValue("");
    fireEvent.click(screen.getByRole("button", { name: "Bỏ cơ sở 2" }));
    expect(screen.queryByLabelText("Tên cơ sở 2")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Thêm cơ sở" }));  // an empty row again
    fireEvent.click(save());
    await waitFor(() => expect(vi.mocked(api.saveRestaurantInfo).mock.calls[0][0].branches).toEqual([BRANCHES[0]]));
  });

  it("hotline sai thì nhắc và khoá Lưu", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(view());
    render(<RestaurantInfoSection />);
    fireEvent.change(await screen.findByLabelText(/Hotline/), { target: { value: "gọi em" } });
    expect(screen.getByText("Hotline chỉ gồm số, dấu cách và + . - ( ).")).toBeInTheDocument();
    expect(save()).toBeDisabled();
  });

  it("ảnh bản đồ: kiểm tra loại và cỡ trước khi tải, rồi gửi kèm khi Lưu", async () => {
    const id = "a".repeat(32);
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(view());
    vi.mocked(api.uploadRestaurantMap).mockResolvedValue({ upload_id: id, size: 3 });
    vi.mocked(api.saveRestaurantInfo).mockResolvedValue(view({ map_upload_id: id, map_url: "/api/media/map-x" }));
    render(<RestaurantInfoSection />);
    const input = await screen.findByLabelText(/Ảnh bản đồ/);
    fireEvent.change(input, { target: { files: [new File(["x"], "map.gif", { type: "image/gif" })] } });
    expect(screen.getByRole("alert")).toHaveTextContent("Ảnh bản đồ phải là PNG hoặc JPG.");
    const big = new File([new Uint8Array(5 * 1024 * 1024 + 1)], "big.png", { type: "image/png" });
    fireEvent.change(input, { target: { files: [big] } });
    expect(screen.getByRole("alert")).toHaveTextContent("Ảnh bản đồ lớn hơn 5 MB.");
    expect(api.uploadRestaurantMap).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { files: [new File(["png"], "map.png", { type: "image/png" })] } });
    expect(await screen.findByText("Đã tải ảnh bản đồ. Bấm Lưu để dùng.")).toBeInTheDocument();
    fireEvent.click(save());
    await waitFor(() => expect(vi.mocked(api.saveRestaurantInfo).mock.calls[0][0].map_upload_id).toBe(id));
    expect(await screen.findByRole("img", { name: "Bản đồ" })).toHaveAttribute("src", "/api/media/map-x");
  });

  it("lưu được nhưng không còn chỗ cho bản đồ thì nhắc bằng lời thường", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(view());
    vi.mocked(api.saveRestaurantInfo).mockResolvedValue(view({ note: "end_card_map_dropped" }));
    const { container } = render(<RestaurantInfoSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Lưu" }));
    expect(
      await screen.findByText("Đã lưu, nhưng thông tin dài nên thẻ kết thúc sẽ không có bản đồ. Viết ngắn lại nếu muốn hiện bản đồ.")
    ).toBeInTheDocument();
    expect(screen.queryByText("Đã lưu thông tin nhà hàng.")).toBeNull();
    expect(screen.queryByText(/end_card/)).toBeNull();
    expectNoBannedWords(container);
  });

  it("máy chủ báo quá dài cho thẻ thì nói bằng lời thường", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(view());
    vi.mocked(api.saveRestaurantInfo).mockRejectedValue(
      Object.assign(new Error("x"), { status: 422, code: "end_card_too_long" })
    );
    render(<RestaurantInfoSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Lưu" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Thông tin quá dài, không vừa thẻ kết thúc.");
  });
});
