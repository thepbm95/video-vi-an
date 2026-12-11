import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";
import { asTimelineDetail, makeEditorTimeline } from "../editorFixtures";
import * as endCardApi from "./endCardApi";
import EndCardSection from "./EndCardSection";
import { END_CARD_ADD_INFO, END_CARD_ARIA, END_CARD_LABEL, END_CARD_REBUILD, END_CARD_SETTINGS_HREF } from "./endCardText";

vi.mock("@/lib/api");
vi.mock("./endCardApi");

const detail = (endCard: boolean | null) => {
  const base = makeEditorTimeline();
  return asTimelineDetail({ ...base, data: { ...base.data, end_card: endCard } });
};
const info = (saved: boolean) => ({ saved, display_name: saved ? "Quán thử" : "", branches: [] }) as unknown as Awaited<ReturnType<typeof api.getRestaurantInfo>>;
const toggle = () => screen.getByRole("switch", { name: END_CARD_ARIA });

describe("EndCardSection: công tắc thẻ kết", () => {
  beforeEach(() => vi.resetAllMocks());

  it("chưa có thông tin quán: công tắc tắt mờ, có lời nhắc liên kết tới Cài đặt, không gọi máy chủ khi bấm", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(info(false));
    const { container } = render(<EndCardSection timeline={detail(false)} onTimeline={vi.fn()} />);
    const link = await screen.findByRole("link", { name: END_CARD_ADD_INFO });
    expect(link).toHaveAttribute("href", END_CARD_SETTINGS_HREF);
    expect(toggle()).toBeDisabled();
    expect(screen.getByText(END_CARD_LABEL)).toBeInTheDocument();
    fireEvent.click(toggle());
    expect(endCardApi.setEndCard).not.toHaveBeenCalled();
    expectNoBannedWords(container);
  });

  it("có thông tin quán: bật gửi enabled=true, báo cần dựng lại, và đưa bản máy chủ trả ra ngoài", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(info(true));
    const next = detail(true);
    vi.mocked(endCardApi.setEndCard).mockResolvedValue({ timeline: next, fixes: [] });
    const onTimeline = vi.fn();
    const { container } = render(<EndCardSection timeline={detail(false)} onTimeline={onTimeline} />);
    await waitFor(() => expect(toggle()).toBeEnabled());
    expect(toggle()).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle());
    await waitFor(() => expect(onTimeline).toHaveBeenCalledWith(next));
    expect(endCardApi.setEndCard).toHaveBeenCalledWith(expect.any(String), true);
    expect(await screen.findByText(END_CARD_REBUILD)).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("đang bật: bấm là tắt (enabled=false), kể cả khi thông tin quán không còn", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(info(false));
    vi.mocked(endCardApi.setEndCard).mockResolvedValue({ timeline: detail(false), fixes: [] });
    render(<EndCardSection timeline={detail(true)} onTimeline={vi.fn()} />);
    await screen.findByRole("switch", { name: END_CARD_ARIA });
    expect(toggle()).toHaveAttribute("aria-checked", "true");
    expect(toggle()).toBeEnabled();
    fireEvent.click(toggle());
    await waitFor(() => expect(endCardApi.setEndCard).toHaveBeenCalledWith(expect.any(String), false));
  });

  it("máy chủ từ chối: hiện lời tiếng Việt, không báo đã lưu", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(info(true));
    vi.mocked(endCardApi.setEndCard).mockRejectedValue(new Error("boom"));
    const { container } = render(<EndCardSection timeline={detail(false)} onTimeline={vi.fn()} />);
    await waitFor(() => expect(toggle()).toBeEnabled());
    fireEvent.click(toggle());
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText(END_CARD_REBUILD)).not.toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("video đã duyệt: công tắc khoá", async () => {
    vi.mocked(api.getRestaurantInfo).mockResolvedValue(info(true));
    render(<EndCardSection timeline={detail(false)} locked onTimeline={vi.fn()} />);
    expect(toggle()).toBeDisabled();
  });
});
