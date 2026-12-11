import type { RenderStatus } from "@/lib/api";

export type CreateStep = "describe" | "ideas" | "script" | "render";

export const CREATE_STEPS: readonly CreateStep[] = ["describe", "ideas", "script", "render"];

export const STEP_LABELS: Record<CreateStep, string> = {
  describe: "Mô tả",
  ideas: "Chọn ý tưởng",
  script: "Xem kịch bản",
  render: "Dựng & tải",
};

/** `?step=&job=&concept=&timeline=`: `job` is the job the current step watches. */
export interface CreateQuery {
  step: CreateStep | null;
  job: string | null;
  concept: string | null;
  timeline: string | null;
}

export function parseCreateQuery(params: URLSearchParams): CreateQuery {
  const clean = (name: string) => {
    const value = params.get(name)?.trim();
    return value ? value : null;
  };
  const raw = clean("step");
  const step = raw && (CREATE_STEPS as readonly string[]).includes(raw) ? (raw as CreateStep) : null;
  return { step, job: clean("job"), concept: clean("concept"), timeline: clean("timeline") };
}

export function createQueryParams(q: Partial<CreateQuery>): Record<string, string | null> {
  return { step: q.step ?? null, job: q.job ?? null, concept: q.concept ?? null, timeline: q.timeline ?? null };
}

/** Link into "Tạo video" from another page (Video của tôi, reminders). */
export function createHref(q: Partial<CreateQuery>): string {
  const fresh = new URLSearchParams();
  for (const [name, value] of Object.entries(createQueryParams(q))) {
    if (value) fresh.set(name, value);
  }
  const qs = fresh.toString();
  return qs ? `/?${qs}` : "/";
}

export function resolveStep(q: CreateQuery, renderStatus: RenderStatus | null): CreateStep {
  if (q.timeline) {
    // An explicit step wins, so the step bar can go back to ① / ② while the script stays in the link.
    if (q.step) return q.step;
    return renderStatus ? "render" : "script";
  }
  if (q.step === "ideas" || q.job) return "ideas";
  return "describe";
}

/** Sau "Viết kịch bản" ở "Video của tôi": đi xem việc đó. Màn v3 (`createV3`) đọc `job` + `mode=write`; màn cũ đọc `step=ideas`. */
export function scriptJobHref(conceptId: string, jobId: string, createV3: boolean): string {
  if (!createV3) return createHref({ step: "ideas", job: jobId, concept: conceptId });
  const fresh = new URLSearchParams({ job: jobId, mode: "write", concept: conceptId });
  return `/?${fresh.toString()}`;
}

/**
 * Link vào một video (`/?timeline=<id>`, không nêu bước): với cờ `editorV3` bước ③ và ④ nhường cho màn Biên tập (task U13).
 * Trả mã video cần mở ở màn Biên tập, hoặc null khi vẫn ở màn cũ. Link có `step=` rõ ràng (đi lại giữa các bước của màn cũ) ở lại màn cũ.
 */
export function editorTimelineOf(q: CreateQuery, editorV3: boolean): string | null {
  return editorV3 && q.timeline && !q.step ? q.timeline : null;
}

export function reachableSteps(q: CreateQuery, renderStatus: RenderStatus | null): CreateStep[] {
  const steps: CreateStep[] = ["describe", "ideas"];
  if (q.timeline) {
    steps.push("script");
    if (renderStatus || q.step === "render") steps.push("render");
  }
  return steps;
}
