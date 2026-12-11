import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import type { StoryboardCoverageOut } from "@/lib/api";
import CoverageBlock from "./CoverageBlock";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, recheckCoverage: vi.fn(), resolveCoverage: vi.fn() };
});
vi.mock("@/features/editor/addScene/AnimatedMaker", () => ({ default: () => null }));

const upload = { action: "upload", label: "Bổ sung clip", note: "Quay hoặc tải thêm clip.", needs_confirm: false };
const animated = { action: "animated", label: "Dùng cảnh hoạt hoạ", note: "Miễn phí: tạo clip hoạt hoạ.", needs_confirm: false };
const coverage = {
  ok: false,
  missing: [{ shot_index: 2, description: "Khách ăn và cười" }],
  covered: [0, 1],
  offers: [upload],
  choice: null,
  unverified_dishes: [],
} as unknown as StoryboardCoverageOut;
const twoOffers = { ...coverage, offers: [upload, animated] } as unknown as StoryboardCoverageOut;

const block = (c: StoryboardCoverageOut) => (
  <CoverageBlock conceptId="c" coverage={c} hasBoard={false} shotCount={5} onChanged={vi.fn()} onEditIdea={vi.fn()} onMakeBoard={vi.fn()} makingBoard={false} />
);

describe("CoverageBlock: Kiểm kho lại ghim ngoài vùng cuộn (K3 vòng 2)", () => {
  it("nút Kiểm kho lại không nằm trong vùng cuộn; các lựa chọn vẫn cuộn được", () => {
    render(block(coverage));
    const button = screen.getByRole("button", { name: "Kiểm kho lại" });
    expect(button.closest(".overflow-y-auto")).toBeNull();
    const offer = screen.getByRole("button", { name: /Bổ sung clip/ });
    expect(offer.closest(".overflow-y-auto")).not.toBeNull();
  });
});

describe("CoverageBlock: một vùng cuộn và nền chọn đúng (K3 vòng 3)", () => {
  it("khối có đúng một vùng cuộn, dùng ed-scroll-bar", () => {
    render(block(twoOffers));
    const scroller = screen.getByRole("button", { name: /Bổ sung clip/ }).closest(".overflow-y-auto");
    expect(scroller).toHaveClass("ed-scroll-bar");
    expect(document.querySelectorAll(".max-h-\\[46vh\\]")).toHaveLength(0);
  });

  it("chọn Dùng cảnh hoạt hoạ thì Bổ sung clip không còn tô màu nút chính; không lồng thêm vùng cuộn", async () => {
    vi.mocked(api.resolveCoverage).mockResolvedValue({ action: "animated", concept_id: "c", coverage, has_storyboard: true, message: "Đã ghi: dùng cảnh hoạt hoạ cho 1 cảnh thiếu.", shots: [], status: "shortlisted" } as never);
    render(block(twoOffers));
    const choice = screen.getByRole("button", { name: /Dùng cảnh hoạt hoạ/ });
    fireEvent.click(choice);
    await waitFor(() => expect(choice).toHaveAttribute("aria-pressed", "true"));
    expect(screen.getByRole("button", { name: /Bổ sung clip/ }).className).not.toContain("bg-ed-primary");
    expect(choice.className).toContain("bg-ed-sel");
    expect(document.querySelectorAll(".max-h-\\[46vh\\]")).toHaveLength(0);
  });
});
