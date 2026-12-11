import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import StepBar from "./StepBar";

describe("StepBar ① ② ③ ④", () => {
  it("đánh dấu bước hiện tại, khoá bước chưa tới, bấm bước đã qua để xem lại", () => {
    const onSelect = vi.fn();
    render(<StepBar current="ideas" reachable={["describe", "ideas"]} onSelect={onSelect} />);
    expect(screen.getByRole("button", { name: "② Chọn ý tưởng" })).toHaveAttribute("aria-current", "step");
    expect(screen.getByRole("button", { name: "③ Xem kịch bản" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "④ Dựng & tải" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "① Mô tả" }));
    expect(onSelect).toHaveBeenCalledWith("describe");
  });
});
