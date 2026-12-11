/**
 * Kiểm chữ của một màn (U-polish mục 1): mọi chữ nhìn thấy phải cỡ từ 12px và đủ tương phản (>= 4.5:1) với nền thật phía sau.
 * Không tính: chữ trong khung xem 9:16 và video (đó là hình của video chứ không phải chữ của giao diện), chữ của nút/ô đã khoá
 * (chuẩn tương phản không đòi với thành phần không dùng được), chữ ẩn, và chữ trong ô chọn kiểu `<option>`.
 */
import type { Page } from "@playwright/test";

export interface TextProblem {
  where: string;
  text: string;
  why: string;
}

export const MIN_FONT_PX = 12;
export const MIN_CONTRAST = 4.5;

export async function findTextProblems(page: Page): Promise<TextProblem[]> {
  return page.evaluate(
    ({ minFont, minContrast }) => {
      type Rgba = [number, number, number, number];
      const parse = (value: string): Rgba | null => {
        const m = value.match(/rgba?\(([^)]+)\)/);
        if (!m) return null;
        const parts = m[1].split(/[ ,/]+/).filter(Boolean).map(Number);
        if (parts.length < 3) return null;
        return [parts[0], parts[1], parts[2], parts.length > 3 ? parts[3] : 1];
      };
      const over = (top: Rgba, bottom: Rgba): Rgba => {
        const a = top[3] + bottom[3] * (1 - top[3]);
        if (a === 0) return [0, 0, 0, 0];
        return [0, 1, 2].map((i) => (top[i] * top[3] + bottom[i] * bottom[3] * (1 - top[3])) / a).concat([a]) as Rgba;
      };
      const lum = (c: Rgba) => {
        const [r, g, b] = [c[0], c[1], c[2]].map((v) => {
          const s = v / 255;
          return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      };
      const ratio = (a: Rgba, b: Rgba) => {
        const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
        return (hi + 0.05) / (lo + 0.05);
      };
      const isHidden = (el: Element) => {
        const style = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        return style.visibility === "hidden" || style.display === "none" || rect.width === 0 || rect.height === 0;
      };
      const skipped = (el: Element): boolean => {
        for (let node: Element | null = el; node; node = node.parentElement) {
          if (node.tagName === "OPTION" || node.tagName === "VIDEO" || node.tagName === "NEXTJS-PORTAL") return true;
          if (node.getAttribute("data-testid") === "stage" || node.getAttribute("data-testid") === "text-art") return true;
          if (node.hasAttribute("disabled") || node.getAttribute("aria-disabled") === "true") return true;
          if (node.tagName === "FIELDSET" && node.hasAttribute("disabled")) return true;
          if (node.tagName === "LABEL" && node.querySelector(":disabled")) return true;
          if (getComputedStyle(node).cursor === "not-allowed") return true;
          const s = node.getAttribute("class") ?? "";
          if (/(^|\s)sr-only(\s|$)/.test(s)) return true;
        }
        return false;
      };
      const frames = [...document.querySelectorAll("div, video, img, p, span")].filter((n) => {
        const r = n.getBoundingClientRect();
        return r.height >= 150 && Math.abs(r.width / r.height - 9 / 16) < 0.012;
      });
      const inFrame = (el: Element) => frames.some((f) => f.contains(el) && f.tagName !== "BODY" && !el.matches("button, a, input, textarea, select"));
      const backdrop = (el: Element): Rgba => {
        let color: Rgba = [0, 0, 0, 0];
        const chain: Element[] = [];
        for (let node: Element | null = el; node; node = node.parentElement) chain.push(node);
        for (const node of chain) {
          const bg = parse(getComputedStyle(node).backgroundColor);
          if (bg && bg[3] > 0) color = over(color, bg);
          if (color[3] >= 0.999) break;
        }
        return over(color, [22, 18, 16, 1]);
      };
      const problems: { where: string; text: string; why: string }[] = [];
      const seen = new Set<Element>();
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const text = (node.textContent ?? "").replace(/\s+/g, " ").trim();
        const el = node.parentElement;
        if (!el || text === "" || seen.has(el) || isHidden(el) || skipped(el) || inFrame(el)) continue;
        seen.add(el);
        const style = getComputedStyle(el);
        const size = parseFloat(style.fontSize);
        const where = `<${el.tagName.toLowerCase()} class="${String(el.getAttribute("class")).slice(0, 70)}">`;
        if (size < minFont - 0.01) problems.push({ where, text: text.slice(0, 40), why: `cỡ chữ ${size}px < ${minFont}px` });
        let opacity = 1;
        for (let n: Element | null = el; n; n = n.parentElement) opacity *= parseFloat(getComputedStyle(n).opacity);
        const fg0 = parse(style.color);
        if (!fg0) continue;
        const bg = backdrop(el);
        const fg = over([fg0[0], fg0[1], fg0[2], fg0[3] * opacity], bg);
        const r = ratio(fg, bg);
        if (r < minContrast) problems.push({ where, text: text.slice(0, 40), why: `tương phản ${r.toFixed(2)}:1 < ${minContrast}:1` });
      }
      return problems;
    },
    { minFont: MIN_FONT_PX, minContrast: MIN_CONTRAST }
  );
}
