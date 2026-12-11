import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ConceptOut } from "@/lib/api";
import { expectNoBannedWords, expectNoTechnicalCode } from "@/test/visibleText";
import IdeaList from "./IdeaList";
import { pickIdeas, type IdeaItem } from "./useIdeas";

const concept = (over: Partial<ConceptOut> & { id: string }): ConceptOut =>
  ({
    pillar: "food_craving",
    summary: "Đôi tay cuốn chả\nHook: Mỗi chiếc chả đều cuốn bằng tay\nKể chuyện món từ đôi tay người bếp.",
    status: "shortlisted",
    format: "story",
    created_at: "2026-12-10T03:00:00Z",
    cover_url: null,
    shot_count: null,
    duration_seconds: null,
    coverage_ok: null,
    coverage_missing: null,
    ...over,
  }) as ConceptOut;

const timeline = (conceptId: string) => ({ id: "tl-1", concept_id: conceptId }) as never;

const props = { loading: false, selectedId: null, onPick: vi.fn(), onMore: vi.fn(), moreDisabled: false };

describe("IdeaList: lỗi tải (U-polish mục 28)", () => {
  it("lỗi tải và danh sách trống: chỉ một khối báo lỗi, không kèm câu 'chưa có ý tưởng'", () => {
    render(<IdeaList {...props} items={[]} error="Không tải được danh sách ý tưởng." />);
    expect(screen.getByRole("alert")).toHaveTextContent("Không tải được danh sách ý tưởng.");
    expect(screen.queryByText(/Chưa có ý tưởng/)).toBeNull();
  });

  it("không lỗi và danh sách trống: câu 'chưa có ý tưởng' như cũ", () => {
    render(<IdeaList {...props} items={[]} />);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText(/Chưa có ý tưởng/)).toBeInTheDocument();
  });
});

describe("IdeaList: danh sách ý tưởng có ảnh", () => {
  it("thẻ có ảnh bìa, tiêu đề, chữ mở đầu, kiểu video, số cảnh và số giây", () => {
    const items: IdeaItem[] = [
      { concept: concept({ id: "c1", cover_url: "/api/media/keyframe-1", shot_count: 6, duration_seconds: 14.2, coverage_ok: true }) },
    ];
    const { container } = render(<IdeaList {...props} items={items} />);
    const card = screen.getByRole("button", { name: /Đôi tay cuốn chả/ });
    expect(card).toHaveTextContent("“Mỗi chiếc chả đều cuốn bằng tay”");
    expect(card).toHaveTextContent("Kể chuyện món");
    expect(card).toHaveTextContent("Đủ cảnh");
    expect(card).toHaveTextContent("6 cảnh · 14 giây");
    expect(container.querySelector("img")).toHaveAttribute("src", "/api/media/keyframe-1");
    expect(screen.getByRole("heading", { name: "Ý tưởng (1)" })).toBeInTheDocument();
  });

  it("ý chưa có bảng phân cảnh: không có ảnh, ghi rõ chưa có bảng, không bịa chip kiểm kho", () => {
    const { container } = render(<IdeaList {...props} items={[{ concept: concept({ id: "c1", status: "proposed" }) }]} />);
    const card = screen.getByRole("button", { name: /Đôi tay cuốn chả/ });
    expect(card).toHaveTextContent("Chưa có bảng phân cảnh");
    expect(card).not.toHaveTextContent("Đủ cảnh");
    expect(card).not.toHaveTextContent(/Thiếu/);
    expect(container.querySelector("img")).toBeNull();
  });

  it("thiếu cảnh: chip hổ phách nói số cảnh thiếu", () => {
    render(<IdeaList {...props} items={[{ concept: concept({ id: "c1", coverage_ok: false, coverage_missing: 2 }) }]} />);
    expect(screen.getByRole("button", { name: /Đôi tay cuốn chả/ })).toHaveTextContent("Thiếu 2 cảnh");
  });

  it("U-state: số liệu kiểm kho đang mở (bảng phải) đè số cũ trong danh sách", () => {
    const items: IdeaItem[] = [{ concept: concept({ id: "c1", coverage_ok: false, coverage_missing: 2 }) }];
    const { rerender } = render(<IdeaList {...props} items={items} liveCoverage={{ c1: { ok: true, missing: 0 } }} />);
    expect(screen.getByRole("button", { name: /Đôi tay cuốn chả/ })).toHaveTextContent("Đủ cảnh");
    rerender(<IdeaList {...props} items={items} liveCoverage={{ c1: { ok: false, missing: 3 } }} />);
    expect(screen.getByRole("button", { name: /Đôi tay cuốn chả/ })).toHaveTextContent("Thiếu 3 cảnh");
    rerender(<IdeaList {...props} items={items} liveCoverage={{ c2: { ok: true, missing: 0 } }} />);
    expect(screen.getByRole("button", { name: /Đôi tay cuốn chả/ })).toHaveTextContent("Thiếu 2 cảnh");
  });

  it("đã có kịch bản thì có chip Đã có kịch bản", () => {
    render(<IdeaList {...props} items={[{ concept: concept({ id: "c1", status: "validated" }), timeline: timeline("c1") }]} />);
    expect(screen.getByRole("button", { name: /Đôi tay cuốn chả/ })).toHaveTextContent("Đã có kịch bản");
  });

  it("bấm thẻ gọi onPick với id; thẻ đang chọn có aria-pressed", () => {
    const onPick = vi.fn();
    render(
      <IdeaList
        {...props}
        onPick={onPick}
        selectedId="c2"
        items={[{ concept: concept({ id: "c1" }) }, { concept: concept({ id: "c2", summary: "Dọn mâm thôi\nHook: Cả nhà ơi" }) }]}
      />
    );
    const list = screen.getByRole("list", { name: "Danh sách ý tưởng" });
    const [first, second] = within(list).getAllByRole("button");
    expect(first).toHaveAttribute("aria-pressed", "false");
    expect(second).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(first);
    expect(onPick).toHaveBeenCalledWith("c1");
  });

  it("Lên ý tưởng khác gọi onMore và khoá khi hai nút tạo đang khoá", () => {
    const onMore = vi.fn();
    const { rerender } = render(<IdeaList {...props} onMore={onMore} items={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Lên ý tưởng khác" }));
    expect(onMore).toHaveBeenCalledTimes(1);
    rerender(<IdeaList {...props} onMore={onMore} moreDisabled items={[]} />);
    expect(screen.getByRole("button", { name: "Lên ý tưởng khác" })).toBeDisabled();
  });

  it("chưa có ý tưởng: nói rõ; đang tải: ghi đang tải", () => {
    const { rerender } = render(<IdeaList {...props} items={[]} />);
    expect(screen.getByText(/Chưa có ý tưởng nào/)).toBeInTheDocument();
    rerender(<IdeaList {...props} loading items={[]} />);
    expect(screen.getByText("Đang tải ý tưởng…")).toBeInTheDocument();
  });

  it("ý đang được AI chỉnh có ghi chú", () => {
    render(<IdeaList {...props} busyIds={["c1"]} items={[{ concept: concept({ id: "c1", shot_count: 3, duration_seconds: 9 }) }]} />);
    expect(screen.getByRole("button", { name: /Đôi tay cuốn chả/ })).toHaveTextContent("AI đang chỉnh");
  });

  it("không có chữ cấm hay mã kỹ thuật dù tóm tắt AI có chữ kỹ thuật", () => {
    const { container } = render(
      <IdeaList
        {...props}
        items={[{ concept: concept({ id: "c1", summary: "Món mới\nHook: Ăn đi (keep_source_audio=false)\nCultural_hook (0–3s) giới thiệu" }) }]}
      />
    );
    expectNoBannedWords(container);
    expectNoTechnicalCode(container);
  });
});

describe("pickIdeas", () => {
  it("bỏ ý bị loại và ý đã cất, mới nhất trước, ghép kịch bản theo ý", () => {
    const items = pickIdeas(
      [
        concept({ id: "old", created_at: "2026-12-01T00:00:00Z" }),
        concept({ id: "rej", status: "rejected" }),
        concept({ id: "arc", status: "archived" }),
        concept({ id: "new", created_at: "2026-12-09T00:00:00Z" }),
      ],
      [timeline("new")]
    );
    expect(items.map((item) => item.concept.id)).toEqual(["new", "old"]);
    expect(items[0].timeline).toBeDefined();
    expect(items[1].timeline).toBeUndefined();
  });

  it("chỉ giữ 30 ý mới nhất", () => {
    const many = Array.from({ length: 40 }, (_, n) =>
      concept({ id: `c${String(n).padStart(2, "0")}`, created_at: new Date(Date.UTC(2026, 11, 1, 0, n)).toISOString() })
    );
    const items = pickIdeas(many, []);
    expect(items).toHaveLength(30);
    expect(items[0].concept.id).toBe("c39");
  });
});
