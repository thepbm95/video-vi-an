import { describe, expect, it } from "vitest";
import {
  STEAM_MIN_TAIL_MS,
  clampMarkMs,
  markTooLate,
  ratioInClip,
  showSteamSection,
  steamClipAt,
  steamToggleLocked,
  type SteamClipFlags,
} from "./steamModel";

const flags = (over: Partial<SteamClipFlags> = {}): SteamClipFlags => ({ clip_index: 0, steam: false, steam_needs_lid_time: false, steam_open_ms: null, ...over });

describe("steamModel: luật phía màn hình cho khói nóng trên cảnh có nồi", () => {
  it("tìm cờ theo chỉ số cảnh; không có thì null", () => {
    const list = [flags({ clip_index: 1 }), flags({ clip_index: 3, steam_needs_lid_time: true })];
    expect(steamClipAt(list, 3)?.steam_needs_lid_time).toBe(true);
    expect(steamClipAt(list, 2)).toBeNull();
  });

  it("chỉ hiện phần hỏi mốc khi cảnh cần mốc hoặc đã có mốc", () => {
    expect(showSteamSection(null)).toBe(false);
    expect(showSteamSection(flags())).toBe(false);
    expect(showSteamSection(flags({ steam: true }))).toBe(false);
    expect(showSteamSection(flags({ steam_needs_lid_time: true }))).toBe(true);
    expect(showSteamSection(flags({ steam_open_ms: 0 }))).toBe(true);
  });

  it("khoá nút BẬT khói khi cần mốc mà chưa có; mốc 0 giây vẫn là có mốc; tắt khói thì không khoá", () => {
    expect(steamToggleLocked(flags({ steam_needs_lid_time: true }))).toBe(true);
    expect(steamToggleLocked(flags({ steam_needs_lid_time: true, steam_open_ms: 0 }))).toBe(false);
    expect(steamToggleLocked(flags({ steam_needs_lid_time: true, steam: true }))).toBe(false);
    expect(steamToggleLocked(flags())).toBe(false);
  });

  it("mốc làm tròn về số nguyên ms, trong 0 tới dưới độ dài cảnh (máy chủ từ chối bằng độ dài)", () => {
    expect(clampMarkMs(1234.6, 3000)).toBe(1235);
    expect(clampMarkMs(-50, 3000)).toBe(0);
    expect(clampMarkMs(3000, 3000)).toBe(2999);
    expect(clampMarkMs(9999, 3000)).toBe(2999);
    expect(clampMarkMs(5, 0)).toBe(0);
  });

  it("vị trí trên thanh nằm trong 0-1", () => {
    expect(ratioInClip(1500, 3000)).toBe(0.5);
    expect(ratioInClip(-1, 3000)).toBe(0);
    expect(ratioInClip(4000, 3000)).toBe(1);
    expect(ratioInClip(10, 0)).toBe(0);
  });

  it("mốc còn dưới 800 ms tới cuối cảnh là quá muộn", () => {
    expect(STEAM_MIN_TAIL_MS).toBe(800);
    expect(markTooLate(2300, 3000)).toBe(true);
    expect(markTooLate(2200, 3000)).toBe(false);
  });
});
