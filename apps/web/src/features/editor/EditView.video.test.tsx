import { render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import EditView from "./EditView";
import { makeEditorTimeline } from "./editorFixtures";
import * as transitionApi from "./transition/transitionApi";
import { optionsFixture } from "./transition/transitionFixtures";

const seen = vi.hoisted(() => ({ props: null as null | { currentVideoUrl?: string | null } }));
vi.mock("./EditWorkspace", () => ({
  default: (props: { currentVideoUrl?: string | null }) => {
    seen.props = props;
    return <div>stub-workspace</div>;
  },
}));
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, getTimelineDetail: vi.fn(), getReviewDetail: vi.fn() };
});
vi.mock("./transition/transitionApi", async () => {
  const actual = await vi.importActual<typeof import("./transition/transitionApi")>("./transition/transitionApi");
  return { ...actual, getFormatTransitions: vi.fn() };
});

const reviewDetail = (over: Partial<api.ReviewDetail> = {}) =>
  ({
    id: "r-1",
    status: "awaiting_human_review",
    timeline_id: "tl",
    hashtags: [],
    history: [],
    technical: {},
    editorial: null,
    warnings: [],
    review_url: "/api/reviews/r-1/video",
    preview_url: null,
    ...over,
  }) as unknown as api.ReviewDetail;

describe("EditView truyền video bản này cho màn Biên tập (So trước / sau)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    seen.props = null;
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValue(optionsFixture({ max_strong: 2 }));
    window.history.replaceState(null, "", "/edit/?timeline=tl");
  });
  afterEach(() => window.history.replaceState(null, "", "/"));

  it("có bản dựng: currentVideoUrl là video xem lại của bản dựng gần nhất", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(makeEditorTimeline({ render_id: "r-1", render_status: "awaiting_human_review" }));
    vi.mocked(api.getReviewDetail).mockResolvedValue(reviewDetail());
    render(<EditView />);
    await waitFor(() => expect(seen.props).not.toBeNull());
    expect(seen.props?.currentVideoUrl).toBe("/api/reviews/r-1/video");
  });

  it("chưa có bản dựng: currentVideoUrl là null (không bịa đường dẫn)", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(makeEditorTimeline({ render_id: null, render_status: null }));
    render(<EditView />);
    await waitFor(() => expect(seen.props).not.toBeNull());
    expect(seen.props?.currentVideoUrl).toBeNull();
  });
});
