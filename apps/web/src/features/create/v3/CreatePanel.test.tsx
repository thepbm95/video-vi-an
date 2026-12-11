import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import CreatePanel from "./CreatePanel";
import { useCreateForm, type CreateMode } from "./useCreateForm";

vi.mock("@/lib/api");

const job = { id: "job-1", kind: "concept_generate", status: "queued", attempt: 0, max_attempts: 3, created_at: "2026-12-10T03:00:00Z" } as api.JobOut;
const menu = [{ id: "m1", canonical_name: "Phở Bò Thố Đá", aliases: [], status: "verified" }] as api.MenuItemOut[];

function Harness({ onQueued }: { onQueued: (job: api.JobOut, mode: CreateMode) => void }) {
  const form = useCreateForm(onQueued);
  return <CreatePanel form={form} />;
}

const writeButton = () => screen.getByRole("button", { name: "Viết luôn" });
const ideasButton = () => screen.getByRole("button", { name: "Xem ý tưởng trước" });
const menuChecked = () => waitFor(() => expect(writeButton()).toBeEnabled());
const openAdvanced = () => fireEvent.click(screen.getByRole("button", { name: /Nâng cao/ }));

describe("CreatePanel (màn Tạo video v3): ô ý tưởng, chip kiểu, hai nút, Nâng cao", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getMenuItems).mockResolvedValue(menu);
    vi.mocked(api.generateConcepts).mockResolvedValue(job);
  });

  it("LUẬT CỨNG: chưa có thực đơn đã duyệt thì báo rõ, dẫn tới Cài đặt và khoá cả hai nút", async () => {
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    render(<Harness onQueued={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/chưa có menu đã duyệt/i);
    expect(screen.getByRole("link", { name: "Mở Cài đặt · Menu món" })).toHaveAttribute("href", "/settings#menu");
    expect(writeButton()).toBeDisabled();
    expect(ideasButton()).toBeDisabled();
    fireEvent.click(writeButton());
    fireEvent.click(ideasButton());
    expect(api.generateConcepts).not.toHaveBeenCalled();
  });

  it("đang kiểm tra thực đơn: hai nút khoá và ghi 'Đang kiểm tra menu…'", async () => {
    vi.mocked(api.getMenuItems).mockReturnValue(new Promise(() => undefined));
    render(<Harness onQueued={vi.fn()} />);
    expect(await screen.findByText("Đang kiểm tra menu…")).toBeInTheDocument();
    expect(writeButton()).toBeDisabled();
    expect(ideasButton()).toBeDisabled();
    fireEvent.click(writeButton());
    expect(api.generateConcepts).not.toHaveBeenCalled();
  });

  it("kiểm tra thực đơn lỗi: vẫn khoá, có nút Kiểm tra lại menu; kiểm tra lại được thì mở", async () => {
    vi.mocked(api.getMenuItems).mockRejectedValueOnce(new Error("network"));
    render(<Harness onQueued={vi.fn()} />);
    expect(await screen.findByText("Chưa kiểm tra được menu. Thử lại.")).toBeInTheDocument();
    expect(writeButton()).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Kiểm tra lại menu" }));
    await menuChecked();
    expect(ideasButton()).toBeEnabled();
    expect(api.getMenuItems).toHaveBeenCalledTimes(2);
  });

  it("Viết luôn gửi đúng auto_script true và báo chế độ viết", async () => {
    const onQueued = vi.fn();
    render(<Harness onQueued={onQueued} />);
    await menuChecked();
    fireEvent.click(writeButton());
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ auto_script: true }));
    expect(onQueued).toHaveBeenCalledWith(job, "write");
  });

  it("Xem ý tưởng trước gửi đúng auto_script false và báo chế độ xem ý tưởng", async () => {
    const onQueued = vi.fn();
    render(<Harness onQueued={onQueued} />);
    await menuChecked();
    fireEvent.click(ideasButton());
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ auto_script: false }));
    expect(onQueued).toHaveBeenCalledWith(job, "ideas");
  });

  it("ý tự gõ + chip kiểu video đi vào user_idea và format của cả hai nút", async () => {
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.change(screen.getByLabelText("Ý tưởng của bạn"), { target: { value: "  Chả cá lăng nóng hổi  " } });
    const group = screen.getByRole("group", { name: "Kiểu video" });
    fireEvent.click(within(group).getByRole("button", { name: "Top 3 món" }));
    expect(within(group).getByRole("button", { name: "Top 3 món" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(writeButton());
    await waitFor(() =>
      expect(api.generateConcepts).toHaveBeenLastCalledWith({ auto_script: true, format: "top3", user_idea: "Chả cá lăng nóng hổi" })
    );
    fireEvent.click(ideasButton());
    await waitFor(() =>
      expect(api.generateConcepts).toHaveBeenLastCalledWith({ auto_script: false, format: "top3", user_idea: "Chả cá lăng nóng hổi" })
    );
  });

  it("bấm lại chip đang chọn thì bỏ chọn (về Để AI chọn)", async () => {
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    const group = screen.getByRole("group", { name: "Kiểu video" });
    const chip = within(group).getByRole("button", { name: "Kể chuyện món" });
    fireEvent.click(chip);
    expect(chip).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(chip);
    expect(chip).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(ideasButton());
    await waitFor(() => expect(api.generateConcepts).toHaveBeenCalledWith({ auto_script: false }));
  });

  it("ô ý tưởng tối đa 1500 ký tự", async () => {
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    expect(screen.getByLabelText("Ý tưởng của bạn")).toHaveAttribute("maxLength", "1500");
  });

  it("'Nâng cao' thu gọn mặc định; mở ra có Chủ đề, Số phương án, Nguồn clip", async () => {
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    const toggle = screen.getByRole("button", { name: /Nâng cao/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("group", { name: "Chủ đề" })).toBeNull();
    expect(screen.queryByLabelText("Số phương án")).toBeNull();
    expect(screen.queryByRole("group", { name: "Nguồn clip" })).toBeNull();
    openAdvanced();
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("group", { name: "Chủ đề" })).toBeInTheDocument();
    expect(screen.getByLabelText("Số phương án")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Nguồn clip" })).toBeInTheDocument();
  });

  it("trong Nâng cao: chủ đề, số phương án và đợt clip đi vào GenerateIn", async () => {
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    openAdvanced();
    fireEvent.click(screen.getByLabelText("Món ăn"));
    fireEvent.change(screen.getByLabelText("Số phương án"), { target: { value: "3" } });
    fireEvent.click(screen.getByLabelText(/chỉ một đợt clip/i));
    fireEvent.change(screen.getByLabelText("Tên tệp bắt đầu bằng"), { target: { value: " cha-ca-lang " } });
    fireEvent.click(ideasButton());
    await waitFor(() =>
      expect(api.generateConcepts).toHaveBeenCalledWith({
        auto_script: false,
        pillar: "food_craving",
        drafts: 3,
        source_caption_prefix: "cha-ca-lang",
      })
    );
  });

  it("có chọn kiểu video thì Chủ đề khoá và nói đi theo kiểu; có ý tự gõ thì Số phương án khoá", async () => {
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    openAdvanced();
    fireEvent.click(within(screen.getByRole("group", { name: "Kiểu video" })).getByRole("button", { name: "Hậu trường bếp" }));
    expect(screen.getByRole("group", { name: "Chủ đề" })).toBeDisabled();
    expect(screen.getByText("Chủ đề đi theo kiểu video đã chọn.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Ý tưởng của bạn"), { target: { value: "Bếp lúc 5 giờ sáng" } });
    expect(screen.getByLabelText("Số phương án")).toBeDisabled();
    expect(screen.getByText("Ý bạn gõ chỉ lập một phương án.")).toBeInTheDocument();
  });

  it("Tự chọn clip mà chưa chọn clip nào: cả hai nút khoá, lý do ngay dưới nút", async () => {
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    openAdvanced();
    fireEvent.click(within(screen.getByRole("group", { name: "Nguồn clip" })).getByLabelText("Tự chọn clip"));
    expect(writeButton()).toBeDisabled();
    expect(ideasButton()).toBeDisabled();
    const reason = screen.getByText("Chưa chọn clip nào: bấm “Chọn clip” ở Nguồn clip để chọn ít nhất một clip.");
    expect(writeButton()).toHaveAccessibleDescription(reason.textContent!);
    fireEvent.click(writeButton());
    expect(api.generateConcepts).not.toHaveBeenCalled();
  });

  it("chọn đợt clip mà để trống tên file thì báo và không gửi", async () => {
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    openAdvanced();
    fireEvent.click(screen.getByLabelText(/chỉ một đợt clip/i));
    fireEvent.change(screen.getByLabelText("Tên tệp bắt đầu bằng"), { target: { value: "   " } });
    fireEvent.click(writeButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("Nhập phần đầu tên tệp của đợt clip.");
    expect(api.generateConcepts).not.toHaveBeenCalled();
  });

  it("đang gửi: bấm đúp chỉ gửi một lần", async () => {
    let resolve: (value: api.JobOut) => void = () => undefined;
    vi.mocked(api.generateConcepts).mockReturnValue(new Promise((done) => (resolve = done)));
    render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(writeButton());
    fireEvent.click(writeButton());
    fireEvent.click(ideasButton());
    expect(api.generateConcepts).toHaveBeenCalledTimes(1);
    resolve(job);
    await waitFor(() => expect(writeButton()).toBeEnabled());
  });

  it("lỗi máy chủ hiện câu tiếng Việt, không lộ mã lỗi; nút mở lại", async () => {
    vi.mocked(api.generateConcepts).mockRejectedValueOnce(new Error("Kho clip chưa đủ cảnh phù hợp."));
    const { container } = render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(ideasButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("Kho clip chưa đủ cảnh phù hợp.");
    vi.mocked(api.generateConcepts).mockRejectedValueOnce(new Error("sources_not_ready"));
    fireEvent.click(ideasButton());
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Không gửi được yêu cầu lên ý tưởng. Thử lại sau."));
    expectNoTechnicalCode(container);
    expect(ideasButton()).toBeEnabled();
  });

  it("nút '?' mở lời giải thích; không có chữ cấm hay mã kỹ thuật (kể cả khi mở Nâng cao và lời giải thích)", async () => {
    const { container } = render(<Harness onQueued={vi.fn()} />);
    await menuChecked();
    fireEvent.click(screen.getByRole("button", { name: "Giải thích phần tạo video" }));
    expect(screen.getByRole("note")).toHaveTextContent(/Viết luôn/);
    openAdvanced();
    fireEvent.click(within(screen.getByRole("group", { name: "Nguồn clip" })).getByLabelText("Tự chọn clip"));
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});
