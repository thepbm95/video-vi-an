import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import SteamLidPanel, { type SteamLidPanelProps } from "./SteamLidPanel";

function open(props: Partial<SteamLidPanelProps> = {}) {
  const onToggleSteam = vi.fn();
  const onSetMark = vi.fn();
  const onClearMark = vi.fn();
  const view = render(
    <SteamLidPanel durationMs={3000} steam={false} openMs={null} needsLid onToggleSteam={onToggleSteam} onSetMark={onSetMark} onClearMark={onClearMark} {...props} />
  );
  return { ...view, onToggleSteam, onSetMark, onClearMark };
}

const bar = () => screen.getByRole("slider", { name: "Vị trí trong cảnh" });
const toggle = () => screen.getByRole("button", { name: /^Khói nóng: / });

describe("SteamLidPanel: hỏi 'Vung mở ở giây nào?' trên thanh tua của cảnh", () => {
  it("cảnh cần mốc mà chưa có: hỏi câu hỏi, nút bật khói bị khoá kèm lời giải thích", () => {
    open();
    expect(screen.getByText("Vung mở ở giây nào?")).toBeInTheDocument();
    expect(toggle()).toBeDisabled();
    expect(toggle()).toHaveTextContent("Khói nóng: đang tắt");
    const reason = screen.getByRole("note");
    expect(reason).toHaveTextContent("Chưa bật được khói nóng");
    expect(reason).toHaveTextContent("Hãy chọn giây vung mở và bấm Đặt mốc tại đây ở bên dưới");
    expect(toggle()).toHaveAccessibleDescription(reason.textContent ?? "");
    expect(screen.queryByTestId("steam-mark-tick")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Xoá mốc" })).not.toBeInTheDocument();
  });

  it("bấm 'Đặt mốc tại đây' ghi giờ đang chọn trên thanh (ms từ đầu cảnh)", () => {
    const { onSetMark } = open();
    fireEvent.change(bar(), { target: { value: "12" } });
    expect(screen.getByTestId("steam-position")).toHaveTextContent("Đang chọn: 1,2 giây");
    fireEvent.click(screen.getByRole("button", { name: "Đặt mốc tại đây" }));
    expect(onSetMark).toHaveBeenCalledWith(1200);
  });

  it("thanh tua kéo hết cỡ vẫn cho mốc dưới độ dài cảnh (máy chủ nhận 0 tới dưới độ dài)", () => {
    const { onSetMark } = open();
    fireEvent.change(bar(), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Đặt mốc tại đây" }));
    expect(onSetMark).toHaveBeenCalledWith(2999);
  });

  it("có mốc: vạch hiện trên thanh đúng chỗ, dòng chữ nêu giờ, nút bật khói mở, đổi mốc và xoá mốc", () => {
    const { onSetMark, onClearMark, onToggleSteam } = open({ needsLid: false, openMs: 1500 });
    expect(screen.getByTestId("steam-mark-tick")).toHaveStyle({ left: "50%" });
    expect(screen.getByTestId("steam-mark-text")).toHaveTextContent("Vung mở lúc 1,5 giây của cảnh");
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    expect(toggle()).toBeEnabled();
    expect(bar()).toHaveValue("15");
    fireEvent.change(bar(), { target: { value: "20" } });
    fireEvent.click(screen.getByRole("button", { name: "Đổi mốc tại đây" }));
    expect(onSetMark).toHaveBeenCalledWith(2000);
    fireEvent.click(screen.getByRole("button", { name: "Xoá mốc" }));
    expect(onClearMark).toHaveBeenCalledTimes(1);
    fireEvent.click(toggle());
    expect(onToggleSteam).toHaveBeenCalledWith(true);
  });

  it("mốc ở 0 giây vẫn là có mốc (không bị coi là chưa đặt)", () => {
    open({ needsLid: false, openMs: 0 });
    expect(screen.getByTestId("steam-mark-tick")).toHaveStyle({ left: "0%" });
    expect(toggle()).toBeEnabled();
  });

  it("khói đang bật thì bấm là tắt, và tắt luôn được dù chưa có mốc", () => {
    const { onToggleSteam } = open({ steam: true });
    expect(toggle()).toHaveAttribute("aria-pressed", "true");
    expect(toggle()).toBeEnabled();
    fireEvent.click(toggle());
    expect(onToggleSteam).toHaveBeenCalledWith(false);
  });

  it("mốc sát cuối cảnh (còn dưới 0,8 giây) có lời nhắc khói không kịp hiện", () => {
    open({ needsLid: false, openMs: 2500 });
    expect(screen.getByText(/Mốc sát cuối cảnh/)).toBeInTheDocument();
  });

  it("đang lưu hoặc video đã duyệt: mọi nút và thanh đều khoá (nút ? giải thích vẫn mở được)", () => {
    const controls = () => [...screen.getAllByRole("button").filter((button) => button.getAttribute("aria-label") !== "Giải thích khói nóng"), bar()];
    const first = open({ needsLid: false, openMs: 1000, busy: true });
    expect(screen.getByText("Đang lưu…")).toBeInTheDocument();
    for (const control of controls()) expect(control).toBeDisabled();
    expect(screen.getByRole("button", { name: "Giải thích khói nóng" })).toBeEnabled();
    first.unmount();
    open({ needsLid: false, openMs: 1000, readOnly: true });
    for (const control of controls()) expect(control).toBeDisabled();
  });

  it("lỗi lần lưu trước hiện thành cảnh báo", () => {
    open({ error: "Chưa lưu được mốc mở vung. Bạn thử lại nhé." });
    expect(screen.getByRole("alert")).toHaveTextContent("Chưa lưu được mốc mở vung");
  });

  it("có bản dựng thử thì khung hình theo giờ đang chọn của cảnh; không có thì không có video", () => {
    const first = open({ videoUrl: "/video/review.mp4", videoStartMs: 5000 });
    const video = screen.getByTestId("steam-video") as HTMLVideoElement;
    fireEvent.change(bar(), { target: { value: "10" } });
    expect(video.currentTime).toBeCloseTo(6, 3);
    first.unmount();
    open();
    expect(screen.queryByTestId("steam-video")).not.toBeInTheDocument();
  });

  it("không có từ cấm và mã kỹ thuật ở mọi trạng thái, kể cả chữ trong aria-label", () => {
    for (const props of [{}, { needsLid: false, openMs: 2600 }, { steam: true, needsLid: false, openMs: 1000 }, { busy: true, error: "Chưa lưu được mốc mở vung." }]) {
      const { container, unmount } = open(props);
      expectNoBannedWords(container);
      expectNoTechnicalCode(container);
      unmount();
    }
  });
});
