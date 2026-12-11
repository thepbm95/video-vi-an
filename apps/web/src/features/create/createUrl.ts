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

export function reachableSteps(q: CreateQuery, renderStatus: RenderStatus | null): CreateStep[] {
  const steps: CreateStep[] = ["describe", "ideas"];
  if (q.timeline) {
    steps.push("script");
    if (renderStatus || q.step === "render") steps.push("render");
  }
  return steps;
}
