import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { expectNoBannedWords } from "@/test/visibleText";
import AiReportTab, { AI_REPORT_CLEAN, AI_REPORT_NO_RENDER, type AiReportProps } from "./AiReportTab";

const clips = [
  { timelineInMs: 0, durationMs: 3000 },
  { timelineInMs: 3000, durationMs: 3000 },
  { timelineInMs: 6000, durationMs: 3000 },
];

const props = (over: Partial<AiReportProps> = {}): AiReportProps => ({
  hasRender: true,
  failure: null,
  summary: null,
  items: [],
  points: [],
  sourceTextScenes: [],
  clips,
  onOpenScene: vi.fn(),
  onSeek: vi.fn(),
  ...over,
});

describe("AiReportTab: màn AI báo", () => {
  it("chưa có bản dựng và không có cảnh nào bị báo: nói chưa có gì để AI kiểm", () => {
    const { container } = render(<AiReportTab {...props({ hasRender: false })} />);
    expect(screen.getByText(AI_REPORT_NO_RENDER)).toBeInTheDocument();
    expect(screen.queryByText(AI_REPORT_CLEAN)).not.toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("thẻ bọc nội dung (max-w 760) và dấu ✓ xanh trước câu 'AI không ghi nhận vấn đề nào' (U-polish mục 9)", () => {
    render(<AiReportTab hasRender failure={null} summary={null} items={[]} points={[]} sourceTextScenes={[]} clips={[]} onOpenScene={() => undefined} onSeek={() => undefined} />);
    const section = screen.getByRole("region", { name: "AI báo" });
    expect(section).toHaveClass("max-w-[760px]", "bg-ed-panel", "border", "rounded-[14px]");
    const clean = screen.getByText("AI không ghi nhận vấn đề nào.");
    expect(clean.querySelector("span")).toHaveTextContent("✓");
    expect(clean.querySelector("span")).toHaveClass("text-ed-ok");
  });

  it("đã có bản dựng và AI không báo gì: nói rõ, không bịa vấn đề", () => {
    render(<AiReportTab {...props()} />);
    expect(screen.getByText(AI_REPORT_CLEAN)).toBeInTheDocument();
  });

  it("chỗ AI báo có giờ: hiện giờ, cảnh, câu tiếng Việt; bấm tua hoặc mở đúng cảnh theo giờ", () => {
    const onOpenScene = vi.fn();
    const onSeek = vi.fn();
    render(
      <AiReportTab
        {...props({
          points: [{ text: "Chữ trên hình bị tràn khung", serious: true, atMs: 4200 }],
          items: [{ text: "Chữ trên hình bị tràn khung (lúc 00:04)", serious: true }],
          onOpenScene,
          onSeek,
        })}
      />
    );
    const list = screen.getByRole("list", { name: "Theo từng đoạn của video" });
    expect(within(list).getByText("00:04")).toBeInTheDocument();
    expect(within(list).getByText("Cảnh 2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Xem đoạn này" }));
    expect(onSeek).toHaveBeenCalledWith(4200);
    fireEvent.click(screen.getByRole("button", { name: "Mở cảnh 2" }));
    expect(onOpenScene).toHaveBeenCalledWith(1);
    // Câu có giờ không bị liệt kê lần hai ở danh sách chung.
    expect(screen.queryByRole("list", { name: "Chỗ cần xem lại" })).not.toBeInTheDocument();
  });

  it("chỗ AI báo không có giờ vào danh sách chung, màu theo mức nặng nhẹ", () => {
    render(<AiReportTab {...props({ items: [{ text: "Đoạn kết chưa đủ hấp dẫn", serious: false }, { text: "File video không phát được", serious: true }] })} />);
    const list = screen.getByRole("list", { name: "Chỗ cần xem lại" });
    expect(within(list).getByText("Đoạn kết chưa đủ hấp dẫn")).toHaveClass("text-ed-warn");
    expect(within(list).getByText("File video không phát được")).toHaveClass("text-ed-bad");
  });

  it("cảnh có chữ sẵn trong clip gốc: mở đúng cảnh", () => {
    const onOpenScene = vi.fn();
    render(<AiReportTab {...props({ sourceTextScenes: [2], onOpenScene, hasRender: false })} />);
    expect(screen.queryByText(AI_REPORT_NO_RENDER)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mở cảnh 3" }));
    expect(onOpenScene).toHaveBeenCalledWith(2);
  });

  it("bản dựng bị lỗi: hiện lý do bằng lời, không câu 'không có vấn đề'", () => {
    const { container } = render(<AiReportTab {...props({ failure: "Máy chưa dựng được video này." })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Máy chưa dựng được video này.");
    expect(screen.queryByText(AI_REPORT_CLEAN)).not.toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("có tóm tắt của AI thì hiện", () => {
    render(<AiReportTab {...props({ summary: "Video gọn, nhịp ổn." })} />);
    expect(screen.getByText("Video gọn, nhịp ổn.")).toBeInTheDocument();
  });
});
