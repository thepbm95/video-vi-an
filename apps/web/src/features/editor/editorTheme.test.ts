import { readFileSync, existsSync, readdirSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import tailwindConfig from "../../../tailwind.config";

const APP = path.resolve(__dirname, "../../app");
const css = readFileSync(path.join(APP, "globals.css"), "utf8");

/** Màn cũ ③④ nhúng trong "Dựng & duyệt" (LegacyBuild): mọi file màn cũ mà nó kéo theo. */
const LEGACY_SOURCES = [
  "features/create/StepScript.tsx",
  "features/create/StepRender.tsx",
  "features/create/ReportDialog.tsx",
  "features/create/Notice.tsx",
  "features/create/ReviewResult.tsx",
  "features/create/VoiceoverChoice.tsx",
  "features/create/ConfirmPanel.tsx",
  "features/create/ScriptTextEditor.tsx",
  "features/create/SceneStrip.tsx",
  "features/jobs/ClaudeWaitNotice.tsx",
  "features/editor/LegacyBuild.tsx",
];
const SRC = path.resolve(__dirname, "../..");
/** Lớp màu cũ (bảng slate/orange/amber/emerald/red/sky, trắng/đen) kể cả tiền tố hover:/disabled:/focus:. */
const OLD_COLOR = /(?<![\w-])((?:(?:hover|focus|disabled|placeholder|focus-visible):)*(?:bg|text|border|ring|from|to|via|fill|stroke|shadow|outline)-(?:slate|gray|zinc|orange|amber|yellow|emerald|green|red|rose|sky|blue|indigo|white)(?:-\d+)?(?:\/\d+)?)(?![\w-])/g;
const cssClass = (name: string) => "." + name.replace(/[:/.]/g, (ch) => "\\" + ch);

describe("màn cũ ③④ trong Dựng & duyệt đổi sang màu nâu v3", () => {
  const used = new Set<string>();
  for (const rel of LEGACY_SOURCES) {
    const text = readFileSync(path.join(SRC, rel), "utf8");
    for (const m of text.matchAll(OLD_COLOR)) used.add(m[1]);
  }

  it("quét được các lớp màu cũ của màn nhúng", () => {
    expect(used.size).toBeGreaterThan(30);
  });

  it("mọi lớp màu cũ trong màn nhúng đều có luật ghi đè trong phạm vi .ed-legacy (màn cũ ngoài editor giữ nguyên)", () => {
    const missing = [...used].filter((name) => !css.includes(".ed-legacy " + cssClass(name)));
    expect(missing).toEqual([]);
  });

  it("luật ghi đè chỉ dùng màu của bảng nâu v3, không có hex lạ", () => {
    const palette = new Set(["#161210", "#201a17", "#2a221e", "#3a2823", "#6e453b", "#9c5540", "#ddc5a5", "#f5efe8", "#bfb3a6", "#a89c90", "#6bbf73", "#e0a84f", "#d9774a", "#c9a15a", "#4fb3a6", "#0f0c0a"]);
    const block = css.slice(css.indexOf("/* ed-legacy:begin */"), css.indexOf("/* ed-legacy:end */"));
    expect(block.length).toBeGreaterThan(200);
    const hex = [...block.matchAll(/#[0-9a-fA-F]{6}\b/g)].map((m) => m[0].toLowerCase());
    expect(hex.filter((value) => !palette.has(value))).toEqual([]);
  });
});

describe("màn Dựng & duyệt mới (build/) chỉ dùng token màu v3, không dùng lớp màu cũ", () => {
  const dir = path.join(SRC, "features/editor/build");
  const files = readdirSync(dir).filter((name) => name.endsWith(".tsx") && !name.endsWith(".test.tsx"));

  it("có các file màn để quét", () => {
    expect(files.length).toBeGreaterThanOrEqual(5);
  });

  for (const name of files) {
    it(`${name}: không có lớp màu slate/orange/amber/emerald/red/sky hay trắng đen thô`, () => {
      const text = readFileSync(path.join(dir, name), "utf8");
      expect([...text.matchAll(OLD_COLOR)].map((m) => m[1])).toEqual([]);
    });
  }
});

describe("khung màn biên tập: font tự đóng gói và màu nâu v3", () => {
  it("globals.css chỉ trỏ tới file font trong app/fonts, không CDN, không @import từ mạng", () => {
    const urls = [...css.matchAll(/url\(\s*["']?([^)"']+)["']?\s*\)/g)].map((m) => m[1]);
    expect(urls.length).toBeGreaterThanOrEqual(4);
    for (const url of urls) {
      expect(url).toMatch(/^\.\/fonts\/[A-Za-z0-9._-]+\.ttf$/);
      expect(existsSync(path.join(APP, url))).toBe(true);
    }
    expect(css).not.toMatch(/@import\s+url\(\s*["']?https?:/i);
    expect(css).not.toMatch(/https?:\/\//i);
  });

  it("khai báo đủ hai họ font, mỗi họ kèm giấy phép OFL", () => {
    expect(css).toMatch(/font-family:\s*"Be Vietnam Pro"/);
    expect(css).toMatch(/font-family:\s*"Baloo 2"/);
    for (const name of ["OFL-bevietnampro.txt", "OFL-baloo2.txt"]) {
      const licence = readFileSync(path.join(APP, "fonts", name), "utf8");
      expect(licence).toMatch(/SIL OPEN FONT LICENSE Version 1\.1/i);
    }
  });

  it("token màu nâu v3 và họ chữ có trong tailwind.config", () => {
    const extend = tailwindConfig.theme?.extend as { colors?: Record<string, Record<string, string>>; fontFamily?: Record<string, string[]> };
    const ed = extend.colors?.ed;
    expect(ed).toMatchObject({ bg: "#161210", panel: "#201A17", accent: "#DDC5A5", primary: "#9C5540" });
    expect(extend.fontFamily?.ed[0]).toBe('"Be Vietnam Pro"');
    expect(extend.fontFamily?.["ed-display"][0]).toBe('"Baloo 2"');
  });
});

describe("tương phản của chữ phụ trên nền nâu v3 (U-polish mục 1): >= 4.5:1", () => {
  const colors = (tailwindConfig.theme?.extend as { colors: { ed: Record<string, string> } }).colors.ed;
  const lum = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const ratio = (a: string, b: string) => {
    const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };

  for (const text of ["muted", "faint", "text", "accent"]) {
    for (const bg of ["bg", "panel", "sub"]) {
      it(`ed.${text} trên ed.${bg}`, () => {
        expect(ratio(colors[text], colors[bg])).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
});
