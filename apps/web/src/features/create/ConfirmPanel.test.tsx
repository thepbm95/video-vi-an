import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ConfirmPanel from "./ConfirmPanel";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const dish: api.ClaimView = {
  index: 0,
  text: "Món Chả Cá Lăng nướng than hoa cổ truyền",
  kind: "dish_name",
  dish_name: "Chả Cá Lăng",
  evidence: [{ note: "ảnh menu" }],
  human_review: true,
  approved: false,
  blocking: true,
  verdict: { status: "unverified" },
};
const other: api.ClaimView = { ...dish, index: 1, kind: "dish_preparation", dish_name: null, text: "Nướng than hoa 2 tiếng" };

describe("ConfirmPanel: Cần bạn xác nhận", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("hỏi bằng câu thường, không lộ chữ kỹ thuật; món đã ổn thì không hỏi", () => {
    const { container } = render(
      <ConfirmPanel
        timelineId="tl-2"
        claims={[dish, { ...dish, index: 3, approved: true }, { ...dish, index: 4, blocking: false }]}
        ideaPending={false}
        onChanged={vi.fn()}
      />
    );
    expect(screen.getAllByTestId("confirm-claim")).toHaveLength(1);
    expect(screen.getByText("Món “Chả Cá Lăng” có đúng tên trong menu không?")).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("không còn gì cần xác nhận thì không hiện khung", () => {
    const { container } = render(
      <ConfirmPanel timelineId="tl-2" claims={[{ ...dish, approved: true }]} ideaPending={false} onChanged={vi.fn()} />
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("LUẬT CỨNG: bấm Đúng phải có ghi chú do người gõ (khoảng trắng không tính)", async () => {
    vi.mocked(api.approveClaim).mockResolvedValue([{ ...dish, approved: true }]);
    const onChanged = vi.fn();
    render(<ConfirmPanel timelineId="tl-2" claims={[dish]} ideaPending={false} onChanged={onChanged} />);
    fireEvent.click(screen.getByRole("button", { name: "Đúng: Chả Cá Lăng" }));
    const confirm = screen.getByRole("button", { name: "Xác nhận" });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Ghi chú của bạn (bắt buộc)"), { target: { value: "   " } });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Ghi chú của bạn (bắt buộc)"), {
      target: { value: " Bếp trưởng xác nhận có cá lăng tươi " },
    });
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(api.approveClaim).toHaveBeenCalledWith("tl-2", 0, { note: "Bếp trưởng xác nhận có cá lăng tươi" })
    );
    expect(onChanged).toHaveBeenCalled();
  });

  it("Sửa tên: món gửi cả câu và tên món; sửa xong vẫn phải bấm Đúng lại", async () => {
    vi.mocked(api.editClaim).mockResolvedValue([dish]);
    const onChanged = vi.fn();
    render(<ConfirmPanel timelineId="tl-2" claims={[dish]} ideaPending={false} onChanged={onChanged} />);
    fireEvent.click(screen.getByRole("button", { name: "Sửa tên: Chả Cá Lăng" }));
    expect(screen.getByLabelText("Câu trong kịch bản")).toHaveValue(dish.text);
    fireEvent.change(screen.getByLabelText("Câu trong kịch bản"), { target: { value: "Chả cá lăng nướng than" } });
    fireEvent.change(screen.getByLabelText("Tên món"), { target: { value: " Chả cá lăng " } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() =>
      expect(api.editClaim).toHaveBeenCalledWith("tl-2", 0, { text: "Chả cá lăng nướng than", dish_name: "Chả cá lăng" })
    );
    expect(onChanged).toHaveBeenCalled();
    expect(await screen.findByText("Đã sửa. Bấm “Đúng” để xác nhận lại món này.")).toBeInTheDocument();
  });

  it("câu không phải tên món: không có ô Tên món; câu trống không lưu được", async () => {
    vi.mocked(api.editClaim).mockResolvedValue([other]);
    render(<ConfirmPanel timelineId="tl-2" claims={[other]} ideaPending={false} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: `Sửa tên: ${other.text}` }));
    expect(screen.queryByLabelText("Tên món")).toBeNull();
    fireEvent.change(screen.getByLabelText("Câu trong kịch bản"), { target: { value: "  " } });
    expect(screen.getByRole("button", { name: "Lưu" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Câu trong kịch bản"), { target: { value: "Nướng than hoa" } });
    fireEvent.click(screen.getByRole("button", { name: "Lưu" }));
    await waitFor(() => expect(api.editClaim).toHaveBeenCalledWith("tl-2", 1, { text: "Nướng than hoa" }));
  });

  it("máy chủ từ chối: câu dễ hiểu, không tải lại", async () => {
    vi.mocked(api.editClaim).mockRejectedValue(
      Object.assign(new Error("Claim không bị cờ"), { status: 409, code: "claim_not_flagged" })
    );
    const onChanged = vi.fn();
    render(<ConfirmPanel timelineId="tl-2" claims={[dish]} ideaPending={false} onChanged={onChanged} />);
    fireEvent.click(screen.getByRole("button", { name: "Sửa tên: Chả Cá Lăng" }));
    fireEvent.click(screen.getByRole("button", { name: "Lưu" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Món này không cần xác nhận nữa.");
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("ý tưởng cần xác nhận: Đồng ý phải kèm lý do do người gõ", async () => {
    vi.mocked(api.approveConceptReview).mockResolvedValue({ ok: true });
    const onChanged = vi.fn();
    render(<ConfirmPanel timelineId="tl-2" claims={[]} ideaPending onChanged={onChanged} />);
    expect(screen.getByTestId("confirm-idea")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Đồng ý" }));
    const confirm = screen.getByRole("button", { name: "Xác nhận đồng ý" });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Lý do của bạn (bắt buộc)"), { target: { value: "   " } });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Lý do của bạn (bắt buộc)"), {
      target: { value: "Kịch bản đúng định vị nhà hàng" },
    });
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(api.approveConceptReview).toHaveBeenCalledWith("tl-2", { note: "Kịch bản đúng định vị nhà hàng" })
    );
    expect(onChanged).toHaveBeenCalled();
  });
  it("ý tưởng cần xác nhận: nói lý do AI ghi, rồi mới hỏi; sửa chữ không làm mất câu hỏi", () => {
    const { container } = render(
      <ConfirmPanel
        timelineId="tl-2"
        claims={[]}
        ideaPending
        ideaReason="Món này chưa có trong menu đã duyệt."
        onChanged={vi.fn()}
      />
    );
    const idea = screen.getByTestId("confirm-idea");
    expect(idea).toHaveTextContent("AI chưa chắc ý tưởng này hợp với nhà hàng.");
    expect(idea).toHaveTextContent("Lý do: Món này chưa có trong menu đã duyệt.");
    expect(idea).toHaveTextContent(
      "Sửa chữ không làm mất câu hỏi này vì AI hỏi về ý tưởng, không phải câu chữ."
    );
    expectNoBannedWords(container);
  });

  it("ý tưởng cần xác nhận mà AI không ghi lý do: nói thẳng là không có", () => {
    render(<ConfirmPanel timelineId="tl-2" claims={[]} ideaPending onChanged={vi.fn()} />);
    expect(screen.getByTestId("confirm-idea")).toHaveTextContent("Lý do: AI không ghi lý do cụ thể.");
  });

  it("lý do của AI chỉ là chữ thường: thẻ HTML không thành thẻ", () => {
    const { container } = render(
      <ConfirmPanel timelineId="tl-2" claims={[]} ideaPending ideaReason="<b>đậm</b>" onChanged={vi.fn()} />
    );
    expect(screen.getByTestId("confirm-idea")).toHaveTextContent("Lý do: <b>đậm</b>");
    expect(container.querySelector("b")).toBeNull();
  });

  it("Không hợp, báo sai: mở hộp Báo sai, không tự gửi gì và không đụng tới Đồng ý", () => {
    const onReportBadIdea = vi.fn();
    render(<ConfirmPanel timelineId="tl-2" claims={[]} ideaPending onReportBadIdea={onReportBadIdea} onChanged={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Không hợp, báo sai" }));
    expect(onReportBadIdea).toHaveBeenCalledTimes(1);
    expect(api.approveConceptReview).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Đồng ý" })).toBeInTheDocument();
  });

  it("không có chỗ mở Báo sai thì không hiện nút Không hợp, báo sai", () => {
    render(<ConfirmPanel timelineId="tl-2" claims={[]} ideaPending onChanged={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Không hợp, báo sai" })).toBeNull();
  });
});
