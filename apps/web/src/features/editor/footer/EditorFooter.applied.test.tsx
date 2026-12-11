import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import EditWorkspace from "../EditWorkspace";
import { asTimelineDetail, makeEditorTimeline, transitionRulesFixture } from "../editorFixtures";
import type { EditorTimelineDetail } from "../editorFixtures.types";
import { optionsFixture } from "../transition/transitionFixtures";

/** Chuyển cảnh / hiệu ứng đã áp ngay lên máy chủ: chân màn phải báo sớm, không gửi một lô rỗng. */
const rev = vi.hoisted(() => ({ reviseBatch: vi.fn(), getTimelineDiff: vi.fn(), getRevisionJob: vi.fn() }));
vi.mock("./reviseApi", async () => {
  const actual = await vi.importActual<typeof import("./reviseApi")>("./reviseApi");
  return { ...actual, ...rev };
});
const tr = vi.hoisted(() => ({ getFormatTransitions: vi.fn(), setTransitions: vi.fn() }));
vi.mock("../transition/transitionApi", () => tr);

function answer(transitions: string[]): EditorTimelineDetail {
  const detail = makeEditorTimeline();
  detail.data.tracks.video = detail.data.tracks.video.map((clip, index) => ({ ...clip, transition_out: transitions[index] as typeof clip.transition_out }));
  return detail;
}

const footer = () => screen.getByRole("status", { name: "Góp ý đang chờ" }).parentElement as HTMLElement;
const sendButton = () => within(footer()).getByRole("button", { name: /^(Gửi AI sửa tất cả|Đang gửi|Đã gửi)/ });
const flush = async (ms = 0) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
};
const diamonds = () => screen.getAllByTestId("transition-diamond");

async function applyOneTransition() {
  tr.setTransitions.mockResolvedValue({ timeline: answer(["cut", "zoom", "whip", "cut"]), fixes: [], event_ids: [{ id: "ev-1", kind: "transition_change", op_index: 0 }] });
  fireEvent.click(screen.getByRole("button", { name: "Đầy đủ" }));
  fireEvent.click(diamonds()[0]);
  const box = await screen.findByRole("dialog", { name: "Chuyển từ cảnh 1 sang cảnh 2" });
  await within(box).findByRole("group", { name: "Các kiểu chuyển cảnh" });
  fireEvent.click(screen.getByRole("button", { name: /^Cắt thẳng\b/ }));
  fireEvent.click(within(box).getByRole("button", { name: "Áp dụng" }));
  await screen.findByRole("status", { name: "Thay đổi chuyển cảnh" });
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  rev.reviseBatch.mockReset().mockResolvedValue({ batch_id: "b1", job_id: "job-1", events: 1 });
  rev.getTimelineDiff.mockReset();
  rev.getRevisionJob.mockReset().mockResolvedValue({ id: "job-1", status: "running" });
  tr.getFormatTransitions.mockReset().mockResolvedValue(optionsFixture());
  tr.setTransitions.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
});

const open = () => render(<EditWorkspace detail={asTimelineDetail(makeEditorTimeline())} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} batchRevise />);

describe("chân màn: góp ý chờ chỉ là chuyển cảnh / hiệu ứng", () => {
  it("báo sớm bằng chữ, nút gửi khoá, không gọi máy chủ", async () => {
    open();
    await applyOneTransition();
    expect(footer()).toHaveTextContent("1 góp ý đang chờ");
    expect(footer()).toHaveTextContent("Chuyển cảnh, hiệu ứng đã áp ngay, không cần gửi AI.");
    const button = sendButton();
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", "Chuyển cảnh, hiệu ứng đã áp ngay, không cần gửi AI.");
    fireEvent.click(button);
    await flush();
    expect(rev.reviseBatch).not.toHaveBeenCalled();
  });

  it("có thêm một góp ý thật (đổi cảnh) thì gửi được, và lô chỉ có góp ý thật", async () => {
    open();
    await applyOneTransition();
    fireEvent.click(screen.getByRole("button", { name: "Đổi cảnh" }));
    expect(footer()).not.toHaveTextContent("không cần gửi AI");
    expect(sendButton()).toBeEnabled();
    fireEvent.click(sendButton());
    await flush();
    expect(rev.reviseBatch).toHaveBeenCalledTimes(1);
    expect(rev.reviseBatch.mock.calls[0][1].scene_reviews).toHaveLength(1);
  });

  it("chưa có góp ý nào: không hiện câu báo sớm (chỉ nút khoá như cũ)", () => {
    open();
    expect(footer()).not.toHaveTextContent("không cần gửi AI");
    expect(sendButton()).toBeDisabled();
  });
});
