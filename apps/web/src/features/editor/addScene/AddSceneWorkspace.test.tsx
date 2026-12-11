import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import EditWorkspace from "../EditWorkspace";
import { asTimelineDetail, keyframeUrl, makeEditorTimeline, transitionRulesFixture } from "../editorFixtures";
import type { EditorTimelineDetail } from "../editorFixtures.types";

const api = vi.hoisted(() => ({
  searchLibrary: vi.fn(),
  insertScene: vi.fn(),
  getFlowOptions: vi.fn(),
  getTimelineFlowJobs: vi.fn(),
  getTimeline: vi.fn(),
  createTimelineFlowJob: vi.fn(),
  cancelFlowJob: vi.fn(),
  importFlowClip: vi.fn(),
}));
vi.mock("./addSceneApi", () => api);

const NEW_SCENE = "00000000-0000-4000-8000-000000000999";

/** Bản máy chủ trả sau khi chèn NEW_SCENE ở vị trí `at` (clip mới, chuyển cảnh cắt). */
function withInserted(at: number): EditorTimelineDetail {
  const detail = makeEditorTimeline();
  const video = detail.data.tracks.video;
  video.splice(at, 0, { ...video[0], scene_id: NEW_SCENE, transition_out: "cut" });
  const lineageClip = { ...detail.lineage.clips[0], scene_id: NEW_SCENE };
  lineageClip.scene = { ...lineageClip.scene!, id: NEW_SCENE, keyframe_urls: [keyframeUrl(NEW_SCENE, 1)] };
  detail.lineage.clips.splice(at, 0, lineageClip);
  detail.lineage.clips.forEach((clip, index) => (clip.index = index));
  return detail;
}

const cards = () => screen.getAllByRole("button", { name: /^Cảnh \d+, / });

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
});

describe("EditWorkspace + Thêm cảnh: cảnh AI của Flow tự vào dải cảnh", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("gói đã chèn cảnh mà dải chưa có: mở tab Cảnh AI Flow thì dải có thêm một thẻ ở đúng chỗ, panel chuyển về panel cảnh", async () => {
    api.getFlowOptions.mockResolvedValue({ balance: "Thiếu ở nguồn", cost_credits: 10, cost_label: "10 lượt mỗi lần tạo", owner_steps: [], warnings: [], situations: [] });
    api.getTimelineFlowJobs.mockResolvedValue([{ id: "j", concept_id: "c", timeline_id: makeEditorTimeline().id, insert_at: 2, status: "imported", inserted: [NEW_SCENE], shot_index: 2, situation_label: "x", prompt_seconds: 5, shot_description: "x" }]);
    api.getTimeline.mockResolvedValue(withInserted(2));
    render(<EditWorkspace detail={asTimelineDetail(makeEditorTimeline())} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} />);
    expect(cards()).toHaveLength(4);
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh vào giữa cảnh 2 và 3" }));
    fireEvent.click(screen.getByRole("button", { name: "Cảnh AI Flow" }));
    await waitFor(() => expect(cards()).toHaveLength(5));
    expect(api.getTimelineFlowJobs).toHaveBeenCalledWith(makeEditorTimeline().id);
    expect(cards()[2]).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("heading", { level: 2, name: "Thêm cảnh vào giữa cảnh 2 và 3" })).not.toBeInTheDocument();
  });
});

describe("EditWorkspace + Thêm cảnh: chèn từ Kho", () => {
  it("chọn cảnh trong Kho và Thêm: dải có thêm một thẻ ở đúng chỗ, cảnh mới được chọn, panel chuyển về panel cảnh", async () => {
    api.searchLibrary.mockResolvedValue([
      { scene_id: NEW_SCENE, source_id: "s", start_ms: 0, end_ms: 3000, keyframe_urls: [keyframeUrl(NEW_SCENE, 1)], lexical: 1, quality: 1, recent_uses: 0, score: 1, similarity: 1, transcript: null },
    ]);
    api.insertScene.mockResolvedValue({ timeline: withInserted(2), fixes: [], events: 1, claim_changes: [], event_ids: [], invalidated_renders: [] });
    render(<EditWorkspace detail={asTimelineDetail(makeEditorTimeline())} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} />);
    expect(cards()).toHaveLength(4);

    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh vào giữa cảnh 2 và 3" }));
    fireEvent.change(screen.getByLabelText("Tìm cảnh trong Kho"), { target: { value: "nồi" } });
    fireEvent.click(screen.getByRole("button", { name: "Tìm cảnh" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Cảnh 1 trong kết quả/ }));
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh này" }));

    await waitFor(() => expect(cards()).toHaveLength(5));
    expect(api.insertScene).toHaveBeenCalledWith(makeEditorTimeline().id, NEW_SCENE, 2);
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 3 / 5" })).toBeInTheDocument();
    expect(cards()[2]).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("heading", { level: 2, name: "Thêm cảnh vào giữa cảnh 2 và 3" })).not.toBeInTheDocument();
    expect(screen.getByRole("status", { name: "Góp ý đang chờ" })).toHaveTextContent("1 góp ý đang chờ");
  });

  it("Đóng chỗ thêm cảnh trả về panel cảnh mà không gọi API", () => {
    render(<EditWorkspace detail={asTimelineDetail(makeEditorTimeline())} title="Video thử" statusLabel="Chưa dựng" rules={transitionRulesFixture} />);
    fireEvent.click(screen.getByRole("button", { name: "Thêm cảnh vào cuối video" }));
    expect(screen.getByRole("heading", { level: 2, name: "Thêm cảnh vào cuối video" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Đóng chỗ thêm cảnh" }));
    expect(screen.getByRole("heading", { level: 2, name: "Cảnh 1 / 4" })).toBeInTheDocument();
    for (const fn of Object.values(api)) expect(fn).not.toHaveBeenCalled();
  });
});
