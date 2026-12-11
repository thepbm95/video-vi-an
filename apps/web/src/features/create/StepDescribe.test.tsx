import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import StepDescribe from "./StepDescribe";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const job = {
  id: "job-gen-1",
  kind: "concept_generate",
  status: "queued",
  attempt: 0,
  max_attempts: 3,
  created_at: "2026-11-06T03:00:00Z",
} as api.JobOut;
const menu = [{ id: "m1", canonical_name: "Phở Bò Thố Đá", aliases: [], status: "verified" }] as api.MenuItemOut[];

const submitButton = () => screen.getByRole("button", { name: "Lên ý tưởng" });
const submit = () => fireEvent.click(submitButton());
// The button opens only once the menu check has answered "ok".
const menuChecked = () => waitFor(() => expect(submitButton()).toBeEnabled());

describe("StepDescribe (bước ① Mô tả)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getMenuItems).mockResolvedValue(menu);
    vi.mocked(api.generateConcepts).mockResolvedValue(job);
  });

  it("LUẬT CỨNG: chưa có menu đã duyệt thì báo rõ, dẫn tới Cài đặt > Menu món và khoá nút Lên ý tưởng", async () => {
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    render(<StepDescribe onQueued={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/chưa có menu đã duyệt/i);
    expect(screen.getByRole("link", { name: "Mở Cài đặt > Menu món" })).toHaveAttribute("href", "/settings#menu");
    const button = screen.getByRole("button", { name: "Lên ý tưởng" });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(api.generateConcepts).not.toHaveBeenCalled();
  });

  describe("LUẬT CỨNG: kiểm tra menu khoá nút tới khi biết chắc có menu", () => {
    it("đang kiểm tra menu: nút khoá, ghi 'Đang kiểm tra menu…', bấm không gửi gì", async () => {
      vi.mocked(api.getMenuItems).mockReturnValue(new Promise(() => undefined));
      render(<StepDescribe onQueued={vi.fn()} />);
      expect(await screen.findByText("Đang kiểm tra menu…")).toBeInTheDocument();
      expect(submitButton()).toBeDisabled();
      submit();
      expect(api.generateConcepts).not.toHaveBeenCalled();
    });

    it("kiểm tra menu lỗi: nút vẫn khoá, có nút Kiểm tra lại menu; kiểm tra lại được thì mở khoá", async () => {
      vi.mocked(api.getMenuItems).mockRejectedValueOnce(new Error("network"));
      render(<StepDescribe onQueued={vi.fn()} />);
      expect(await screen.findByText("Chưa kiểm tra được menu. Thử lại.")).toBeInTheDocument();
      expect(submitButton()).toBeDisabled();
      submit();
      expect(api.generateConcepts).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "Kiểm tra lại menu" }));
      await menuChecked();
      expect(screen.queryByText("Chưa kiểm tra được menu. Thử lại.")).toBeNull();
      expect(screen.queryByRole("button", { name: "Kiểm tra lại menu" })).toBeNull();
      expect(api.getMenuItems).toHaveBeenCalledTimes(2);
    });

    it("menu có món đã duyệt: mở khoá, không còn dòng kiểm tra", async () => {
      render(<StepDescribe onQueued={vi.fn()} />);
      await menuChecked();
      expect(screen.queryByText("Đang kiểm tra menu…")).toBeNull();
    });
  });

  it("mặc định (Để AI chọn, 1 phương án, tất cả clip, không ghi chú) thì gửi thân rỗng", async () => {
    const onQueued = vi.fn();
    render(<StepDescribe onQueued={onQueued} />);
    await menuChecked();
    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({}));
    expect(onQueued).toHaveBeenCalledWith(job);
  });

  it("gửi chủ đề, số phương án (>1), đợt clip và mô tả đã cắt khoảng trắng", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(screen.getByLabelText("Món ăn"));
    fireEvent.change(screen.getByLabelText("Số phương án"), { target: { value: "3" } });
    fireEvent.click(screen.getByLabelText(/chỉ một đợt clip/i));
    fireEvent.change(screen.getByLabelText("Tên file bắt đầu bằng"), { target: { value: " cha-ca-lang " } });
    fireEvent.change(screen.getByLabelText("Bạn muốn video thế nào?"), {
      target: { value: "  Món mới: Chả cá lăng, có ở cả 2 cơ sở  " },
    });
    submit();
    await waitFor(() =>
      expect(api.generateConcepts).toHaveBeenCalledWith({
        pillar: "food_craving",
        drafts: 3,
        source_caption_prefix: "cha-ca-lang",
        campaign_note: "Món mới: Chả cá lăng, có ở cả 2 cơ sở",
      })
    );
  });

  it("chỉ có mô tả, không chọn đợt clip: gửi mô tả mà không gửi tên file", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.change(screen.getByLabelText("Bạn muốn video thế nào?"), { target: { value: "  Món mới tuần này  " } });
    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ campaign_note: "Món mới tuần này" }));
  });

  it("chọn 1 phương án thì không gửi drafts; Câu chuyện nhà hàng gửi brand_story", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(screen.getByLabelText("Câu chuyện nhà hàng"));
    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ pillar: "brand_story" }));
  });

  it("chọn một đợt clip mà để trống tên file thì báo và không gửi", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(screen.getByLabelText(/chỉ một đợt clip/i));
    fireEvent.change(screen.getByLabelText("Tên file bắt đầu bằng"), { target: { value: "   " } });
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Nhập phần đầu tên file của đợt clip.");
    expect(api.generateConcepts).not.toHaveBeenCalled();
  });

  it("ô mô tả tối đa 1000 ký tự, có bộ đếm; bấm ví dụ để điền", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked(); // let the menu check settle so no state update lands after the test
    const note = screen.getByLabelText("Bạn muốn video thế nào?");
    expect(note).toHaveAttribute("maxLength", "1000");
    fireEvent.change(note, { target: { value: "Phở bò 12h" } });
    expect(screen.getByTestId("note-counter")).toHaveTextContent("10/1000");
    fireEvent.click(screen.getByRole("button", { name: "Khoe nồi nước dùng phở hầm 12 tiếng" }));
    expect(note).toHaveValue("Khoe nồi nước dùng phở hầm 12 tiếng");
  });

  it("lỗi máy chủ: hiện câu tiếng Việt; thiếu menu thì có đường dẫn tới Cài đặt", async () => {
    vi.mocked(api.generateConcepts).mockRejectedValueOnce(new Error("Không đủ tư liệu cảnh quay để tạo ý tưởng mới"));
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Không đủ tư liệu cảnh quay để tạo ý tưởng mới");

    vi.mocked(api.generateConcepts).mockRejectedValueOnce(
      Object.assign(new Error("Chưa có thực đơn đã duyệt ... POST /api/brand/menu"), { code: "brand_menu_missing" })
    );
    submit();
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/vào cài đặt > menu món/i));
    expect(screen.getByRole("link", { name: "Mở Cài đặt > Menu món" })).toBeInTheDocument();
  });

  it("không có chữ kỹ thuật trong bước Mô tả", async () => {
    const { container } = render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    expectNoBannedWords(container);
  });

  const formatGroup = () => screen.getByRole("group", { name: "Kiểu video" });

  it("chọn kiểu video thì gửi format và không gửi chủ đề; chủ đề đi theo kiểu", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(screen.getByLabelText("Món ăn"));
    fireEvent.click(within(formatGroup()).getByLabelText("Top 3 món"));
    expect(screen.getByRole("group", { name: "Chủ đề" })).toBeDisabled();
    expect(screen.getByText("Chủ đề đi theo kiểu video đã chọn.")).toBeInTheDocument();
    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ format: "top3" }));
  });

  it("chọn kiểu video sau khi đã chọn chủ đề: không còn chủ đề nào được đánh dấu, chỉ gửi format; bỏ kiểu thì chủ đề cũ quay lại", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    const themeGroup = () => screen.getByRole("group", { name: "Chủ đề" });
    fireEvent.click(within(themeGroup()).getByLabelText("Câu chuyện nhà hàng"));
    expect(within(themeGroup()).getByLabelText("Câu chuyện nhà hàng")).toBeChecked();
    fireEvent.click(within(formatGroup()).getByLabelText("Top 3 món"));
    for (const radio of within(themeGroup()).getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(within(themeGroup()).getByText("Chủ đề đi theo kiểu video đã chọn.")).toBeInTheDocument();
    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ format: "top3" }));

    fireEvent.click(within(formatGroup()).getByLabelText("Để AI chọn"));
    expect(within(themeGroup()).getByLabelText("Câu chuyện nhà hàng")).toBeChecked();
  });

  it("quay lại Để AI chọn thì chủ đề dùng lại được", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(within(formatGroup()).getByLabelText("Hậu trường bếp"));
    fireEvent.click(within(formatGroup()).getByLabelText("Để AI chọn"));
    expect(screen.getByRole("group", { name: "Chủ đề" })).toBeEnabled();
    fireEvent.click(screen.getByLabelText("Câu chuyện nhà hàng"));
    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ pillar: "brand_story" }));
  });

  const PICK_REASON = "Chưa chọn clip nào: bấm “Chọn clip” ở Nguồn clip để chọn ít nhất một clip.";
  const sourceGroup = () => screen.getByRole("group", { name: "Nguồn clip" });
  const clip = (id: string, caption: string): api.SourceOut => ({
    id,
    platform: "manual",
    caption,
    source_quality: "original",
    import_status: "indexed",
    scene_count: 3,
    created_at: "2026-11-04T03:00:00Z",
    thumbnail_url: null,
  });

  it("Chỉ clip mới gửi số ngày (mặc định 14); Mới + cũ cũng vậy", async () => {
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(within(sourceGroup()).getByLabelText("Chỉ clip mới"));
    fireEvent.change(screen.getByLabelText("Clip nhập trong"), { target: { value: "7" } });
    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ source_scope: { mode: "new", days: 7 } }));
    fireEvent.click(within(sourceGroup()).getByLabelText("Mới + cũ (ưu tiên mới)"));
    fireEvent.change(screen.getByLabelText("Clip nhập trong"), { target: { value: "14" } });
    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenLastCalledWith({ source_scope: { mode: "mixed", days: 14 } }));
  });

  it("Tự chọn clip: khoá nút tới khi chọn clip thật, rồi gửi đúng danh sách cùng kiểu video", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: [clip("s1", "Chả cá lăng"), clip("s2", "Phở bò")], total: 2, limit: 200, offset: 0 });
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(within(screen.getByRole("group", { name: "Kiểu video" })).getByLabelText("Top 3 món"));
    fireEvent.click(within(sourceGroup()).getByLabelText("Tự chọn clip"));
    expect(submitButton()).toBeDisabled();
    expect(screen.getByText(PICK_REASON)).toBeInTheDocument();
    expect(screen.queryByText("Chưa chọn clip nào.")).toBeNull();
    submit();
    expect(api.generateConcepts).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Chọn clip" }));
    const dialog = await screen.findByRole("dialog", { name: "Tự chọn clip" });
    fireEvent.click(await within(dialog).findByLabelText("Phở bò"));
    fireEvent.click(within(dialog).getByLabelText("Chả cá lăng"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Xong" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("Đã chọn 2 clip: Phở bò, Chả cá lăng")).toBeInTheDocument();
    expect(submitButton()).toBeEnabled();
    submit();
    await waitFor(() =>
      expect(api.generateConcepts).toHaveBeenCalledWith({ format: "top3", source_scope: { mode: "pick", source_ids: ["s2", "s1"] } })
    );
  });

  it("máy chủ báo clip chưa xử lý xong thì hiện câu dễ hiểu", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: [clip("s1", "Chả cá lăng")], total: 1, limit: 200, offset: 0 });
    vi.mocked(api.generateConcepts).mockRejectedValueOnce(Object.assign(new Error("x"), { code: "sources_not_ready" }));
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(within(sourceGroup()).getByLabelText("Tự chọn clip"));
    fireEvent.click(screen.getByRole("button", { name: "Chọn clip" }));
    fireEvent.click(await screen.findByLabelText("Chả cá lăng"));
    fireEvent.click(screen.getByRole("button", { name: "Xong" }));
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Có clip không còn trong kho hoặc chưa xử lý xong.");
  });

  it("Tự chọn clip: tìm, lọc mới, chọn, bỏ chọn trong hộp; Huỷ giữ lựa chọn cũ; mở lại thấy đúng clip đã chọn", async () => {
    const all = [clip("s1", "Chả cá lăng"), clip("s2", "Phở bò"), clip("s3", "Bún chả")];
    vi.mocked(api.getSources).mockImplementation(async (params) => {
      const items = params?.q ? all.filter((c) => c.caption?.includes(params.q ?? "")) : params?.newWithinDays ? [all[2]] : all;
      return { items, total: items.length, limit: 200, offset: 0 };
    });
    render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(within(sourceGroup()).getByLabelText("Tự chọn clip"));

    // Lần 1: tìm "Phở", chọn Phở bò; bỏ tìm, lọc mới, chọn Bún chả; tắt lọc, chọn rồi bỏ Chả cá lăng; Xong.
    fireEvent.click(screen.getByRole("button", { name: "Chọn clip" }));
    let dialog = await screen.findByRole("dialog", { name: "Tự chọn clip" });
    await within(dialog).findByLabelText("Bún chả");
    fireEvent.change(within(dialog).getByLabelText("Tìm theo tên"), { target: { value: "Phở" } });
    await waitFor(() => expect(within(dialog).queryByLabelText("Chả cá lăng")).toBeNull());
    expect(api.getSources).toHaveBeenLastCalledWith({ ready: true, limit: 200, q: "Phở" });
    fireEvent.click(within(dialog).getByLabelText("Phở bò"));
    fireEvent.change(within(dialog).getByLabelText("Tìm theo tên"), { target: { value: "" } });
    fireEvent.click(within(dialog).getByLabelText("Chỉ clip mới trong 14 ngày"));
    await waitFor(() => expect(within(dialog).queryByLabelText("Phở bò")).toBeNull());
    expect(api.getSources).toHaveBeenLastCalledWith({ ready: true, limit: 200, newWithinDays: 14 });
    fireEvent.click(within(dialog).getByLabelText("Bún chả"));
    expect(within(dialog).getByText("Đã chọn 2 clip")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText("Chỉ clip mới trong 14 ngày"));
    fireEvent.click(await within(dialog).findByLabelText("Chả cá lăng"));
    expect(within(dialog).getByLabelText("Phở bò")).toBeChecked();
    expect(within(dialog).getByText("Đã chọn 3 clip")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText("Chả cá lăng"));
    expect(within(dialog).getByLabelText("Chả cá lăng")).not.toBeChecked();
    fireEvent.click(within(dialog).getByRole("button", { name: "Xong" }));
    expect(screen.getByText("Đã chọn 2 clip: Phở bò, Bún chả")).toBeInTheDocument();

    // Lần 2: mở lại thấy đúng 2 clip đã chọn; đổi lựa chọn rồi Huỷ thì không đổi gì.
    fireEvent.click(screen.getByRole("button", { name: "Chọn clip" }));
    dialog = await screen.findByRole("dialog", { name: "Tự chọn clip" });
    expect(await within(dialog).findByLabelText("Phở bò")).toBeChecked();
    expect(within(dialog).getByLabelText("Bún chả")).toBeChecked();
    expect(within(dialog).getByLabelText("Chả cá lăng")).not.toBeChecked();
    expect(within(dialog).getByText("Đã chọn 2 clip")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText("Phở bò"));
    fireEvent.click(within(dialog).getByLabelText("Chả cá lăng"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Huỷ" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("Đã chọn 2 clip: Phở bò, Bún chả")).toBeInTheDocument();

    submit();
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ source_scope: { mode: "pick", source_ids: ["s2", "s3"] } }));
  });

  it("Tự chọn clip mà chưa chọn clip nào: nút khoá và có lý do ngay dưới nút; bỏ hết clip thì khoá lại", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: [clip("s1", "Chả cá lăng")], total: 1, limit: 200, offset: 0 });
    const { container } = render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    expect(screen.queryByText(PICK_REASON)).toBeNull();
    fireEvent.click(within(sourceGroup()).getByLabelText("Tự chọn clip"));
    expect(submitButton()).toBeDisabled();
    const reason = screen.getByText(PICK_REASON);
    expect(submitButton()).toHaveAccessibleDescription(PICK_REASON);
    expect(submitButton().compareDocumentPosition(reason) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Chọn clip" }));
    fireEvent.click(await screen.findByLabelText("Chả cá lăng"));
    fireEvent.click(screen.getByRole("button", { name: "Xong" }));
    expect(submitButton()).toBeEnabled();
    expect(screen.queryByText(PICK_REASON)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Chọn clip" }));
    fireEvent.click(await screen.findByLabelText("Chả cá lăng"));
    fireEvent.click(screen.getByRole("button", { name: "Xong" }));
    expect(screen.queryByText("Chưa chọn clip nào.")).toBeNull();
    expect(submitButton()).toBeDisabled();
    expect(screen.getByText(PICK_REASON)).toBeInTheDocument();
    submit();
    expect(api.generateConcepts).not.toHaveBeenCalled();

    fireEvent.click(within(sourceGroup()).getByLabelText("Tất cả clip"));
    expect(submitButton()).toBeEnabled();
    expectNoBannedWords(container);
  });

  it("máy chủ báo clip chưa xử lý xong (lỗi thật 422) thì hiện câu dễ hiểu, không lộ mã lỗi", async () => {
    vi.mocked(api.getSources).mockResolvedValue({ items: [clip("s1", "Chả cá lăng")], total: 1, limit: 200, offset: 0 });
    const { ApiError } = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    vi.mocked(api.generateConcepts).mockRejectedValueOnce(
      new ApiError(422, "Có clip không còn trong kho hoặc chưa xử lý xong.", "sources_not_ready", "sources_not_ready")
    );
    const { container } = render(<StepDescribe onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(within(sourceGroup()).getByLabelText("Tự chọn clip"));
    fireEvent.click(screen.getByRole("button", { name: "Chọn clip" }));
    fireEvent.click(await screen.findByLabelText("Chả cá lăng"));
    fireEvent.click(screen.getByRole("button", { name: "Xong" }));
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Có clip không còn trong kho hoặc chưa xử lý xong. Mở lại “Tự chọn clip” và chọn lại."
    );
    expect(container.textContent).not.toMatch(/sources_not_ready|s1/);
    expectNoBannedWords(container);
  });
});
