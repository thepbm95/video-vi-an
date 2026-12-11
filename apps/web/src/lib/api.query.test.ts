import { describe, expect, it } from "vitest";
import { withQuery } from "./api";

describe("withQuery", () => {
  it("skips undefined, null, empty, false and 0, keeps order", () => {
    expect(withQuery("/api/x", { a: "1", b: undefined, c: null, d: "", e: false, f: 0, g: 5, h: true })).toBe(
      "/api/x?a=1&g=5&h=true"
    );
  });

  it("returns the bare path when nothing is set", () => {
    expect(withQuery("/api/x", { a: undefined })).toBe("/api/x");
  });
});
