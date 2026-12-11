import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import IdeaList from "@/features/create/v3/IdeaList";
import { CREATE_HELP_TEXT, CREATE_IDEAS_HELP_ARIA, CREATE_IDEAS_HELP_TEXT } from "@/features/create/v3/createText";
import { BOARD_HELP_TEXT } from "@/features/create/storyboard/storyboardText";
import { SCENE_HELP_TEXT } from "./scene/sceneText";
import { AI_HELP, PLAN_HELP } from "./plan/planText";
import { STEAM_HELP_ARIA, STEAM_HELP_TEXT } from "./steam/steamText";
import { BUILD_HELP_TEXT } from "./build/buildText";
import { TEXT_HELP_ARIA, TEXT_HELP_TEXT } from "./text/textText";
import { REVIEW_HELP_TEXT } from "./review/ReviewTab";
import SteamLidPanel from "./steam/SteamLidPanel";
import AiReportTab, { AI_REPORT_HELP_ARIA, AI_REPORT_HELP_TEXT } from "./ai/AiReportTab";

/** H3: lời giải thích của nút "?" từng vùng, đúng chữ Hydrogen viết và Opus duyệt (hydrogen-H3H4/H3-ket-qua.md). */

describe("H3: chữ của các nút ? (đúng bản đã duyệt)", () => {
  it("mỗi vùng có đúng câu giải thích", () => {
    expect(CREATE_HELP_TEXT).toBe("Ghi vài câu ngắn về món hay chuyện quán bạn muốn quay. Bấm Viết luôn để AI dựng kịch bản, hoặc Xem ý tưởng trước để duyệt cảnh.");
    expect(CREATE_IDEAS_HELP_TEXT).toBe("Để trống ô ý tưởng hoặc bấm Lên ý tưởng khác để AI tự nghĩ giúp. Chọn một ý tưởng ở dưới để xem từng cảnh.");
    expect(BOARD_HELP_TEXT).toBe("Xem trước các cảnh theo thứ tự, bấm Hợp hoặc Đổi rồi ghi góp ý. Nếu thiếu cảnh, chọn cách bù ở trên rồi mới sang biên tập.");
    expect(SCENE_HELP_TEXT).toBe("Xem từng cảnh rồi chọn Hợp, Đổi hoặc Bỏ, kèm lý do để AI sửa đúng ý. Xong thì bấm Gửi AI sửa tất cả ở góc dưới.");
    expect(TEXT_HELP_TEXT).toBe("Bấm chữ trên hình hoặc danh sách để sửa lời, cỡ, màu và kéo vị trí. Sửa xong nhớ bấm Lưu chữ đã sửa.");
    expect(REVIEW_HELP_TEXT).toBe("Xem video bản thử, thấy chỗ chưa ưng thì bấm Góp ý tại đây để ghi đúng lúc đó. Mọi ghi chú được gửi chung ở góc dưới.");
    expect(AI_REPORT_HELP_TEXT).toBe("Bấm Xem đoạn này để xem đúng lúc đó, hoặc Mở cảnh để sửa ngay. Cảnh có chữ sẵn trong clip gốc dễ bị chữ mới đè lên.");
    expect(BUILD_HELP_TEXT).toBe("Đánh dấu đúng tên món và kiểm tra giọng đọc trước khi bấm Dựng video. Xem thử ưng ý thì Chốt duyệt để tải video nét cao về đăng.");
    expect(PLAN_HELP).toBe("Chọn bộ chữ chung cho cả video và xem kiểu chữ, màu nhấn, số chuyển cảnh mạnh AI đã chọn. Đổi bộ chữ ở đây được lưu ngay.");
    expect(AI_HELP).toBe("AI gợi ý thêm hiệu ứng 3D miễn phí hoặc cảnh AI tốn lượt cho từng cảnh. Bấm Dùng chỉ đánh dấu dự kiến, chưa tạo ngay.");
    expect(STEAM_HELP_TEXT).toBe("Dành cho cảnh có nồi đậy vung: kéo thanh tới đúng lúc mở nắp rồi bấm Đặt mốc tại đây. Có mốc xong mới bật được Khói nóng.");
  });

  it("không có từ cấm và không lộ mã", () => {
    for (const text of [CREATE_HELP_TEXT, CREATE_IDEAS_HELP_TEXT, BOARD_HELP_TEXT, SCENE_HELP_TEXT, TEXT_HELP_TEXT, REVIEW_HELP_TEXT, AI_REPORT_HELP_TEXT, BUILD_HELP_TEXT, PLAN_HELP, AI_HELP, STEAM_HELP_TEXT]) {
      const { container, unmount } = render(<p>{text}</p>);
      expectNoBannedWords(container);
      expectNoTechnicalCode(container);
      unmount();
    }
  });
});

describe("H3: vùng mới có nút ?", () => {
  it("danh sách ý tưởng: ? mở câu giải thích, bấm lại thì đóng", () => {
    render(<IdeaList items={[]} loading={false} selectedId={null} onPick={vi.fn()} onMore={vi.fn()} moreDisabled={false} />);
    const help = screen.getByRole("button", { name: CREATE_IDEAS_HELP_ARIA });
    expect(help).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText(CREATE_IDEAS_HELP_TEXT)).toBeNull();
    fireEvent.click(help);
    expect(screen.getByText(CREATE_IDEAS_HELP_TEXT)).toBeInTheDocument();
    fireEvent.click(help);
    expect(screen.queryByText(CREATE_IDEAS_HELP_TEXT)).toBeNull();
  });

  it("khói nóng: ? cạnh tiêu đề", () => {
    render(<SteamLidPanel durationMs={3000} steam={false} openMs={null} needsLid onToggleSteam={vi.fn()} onSetMark={vi.fn()} onClearMark={vi.fn()} />);
    const help = screen.getByRole("button", { name: STEAM_HELP_ARIA });
    fireEvent.click(help);
    expect(screen.getByText(STEAM_HELP_TEXT)).toBeInTheDocument();
  });

  it("AI báo: ? cạnh tiêu đề", () => {
    render(
      <AiReportTab hasRender failure={null} summary={null} items={[]} points={[]} sourceTextScenes={[]} clips={[]} onOpenScene={vi.fn()} onSeek={vi.fn()} />
    );
    fireEvent.click(screen.getByRole("button", { name: AI_REPORT_HELP_ARIA }));
    expect(screen.getByText(AI_REPORT_HELP_TEXT)).toBeInTheDocument();
  });

  it("tên nhãn ? của Lời & chữ có chữ giải thích", () => {
    expect(TEXT_HELP_ARIA).toMatch(/Giải thích/);
  });
});
