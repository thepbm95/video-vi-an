import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import GuideSteps from "./GuideSteps";
import { GUIDE_STEPS } from "./editorText";
import { EDITOR_STEPS, EDITOR_STEP_HINTS, findBannedWords } from "@/lib/labels";
import { expectNoBannedWords } from "@/test/visibleText";

describe("GuideSteps: 3 bước hướng dẫn của màn biên tập", () => {
  it("ba bước lấy từ một nguồn EDITOR_STEPS (lib/labels.ts)", () => {
    expect(EDITOR_STEPS).toEqual(["Xem cảnh và sửa chữ", "Đánh dấu và gửi AI sửa", "Dựng thử và chốt duyệt"]);
    expect(GUIDE_STEPS.map((step) => step.label)).toEqual([...EDITOR_STEPS]);
  });

  it("hiện đủ các bước theo thứ tự, bước hiện tại có aria-current=step", () => {
    render(<GuideSteps steps={GUIDE_STEPS} current={2} />);
    const list = screen.getByRole("list", { name: "Các bước" });
    expect(list.querySelectorAll("li")).toHaveLength(EDITOR_STEPS.length);
    expect(screen.getByRole("button", { name: /Đánh dấu và gửi AI sửa/ })).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("button", { name: /Xem cảnh và sửa chữ/ })).not.toHaveAttribute("aria-current");
  });

  it("bước đã qua hiện dấu ✓, bước chưa tới hiện số", () => {
    render(<GuideSteps steps={GUIDE_STEPS} current={3} />);
    expect(screen.getByRole("button", { name: /Xem cảnh và sửa chữ/ })).toHaveTextContent("✓");
    expect(screen.getByRole("button", { name: /Đánh dấu và gửi AI sửa/ })).toHaveTextContent("✓");
    expect(screen.getByRole("button", { name: /Dựng thử và chốt duyệt/ })).toHaveTextContent("3");
  });

  it("gợi ý nằm ở title và bấm bước thì gọi onStep với số bước (1-based)", () => {
    const onStep = vi.fn();
    render(<GuideSteps steps={GUIDE_STEPS} current={1} onStep={onStep} />);
    const button = screen.getByRole("button", { name: /Dựng thử và chốt duyệt/ });
    expect(button).toHaveAttribute("title", EDITOR_STEP_HINTS[2]);
    fireEvent.click(button);
    expect(onStep).toHaveBeenCalledWith(3);
  });

  it("chữ của ba bước và gợi ý không có từ cấm, không có chữ kỹ thuật", () => {
    for (const text of [...EDITOR_STEPS, ...EDITOR_STEP_HINTS]) expect(findBannedWords(text), text).toEqual([]);
    const { container } = render(<GuideSteps steps={GUIDE_STEPS} current={1} />);
    expectNoBannedWords(container);
  });
});
