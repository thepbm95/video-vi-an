import type { ClaimView, RenderStatus } from "@/lib/api";
import { IN_FLIGHT_STATUSES } from "@/lib/labels";

/** Hard rule: a dish the API flags as blocking and nobody approved blocks the render. */
export const isUnconfirmedClaim = (claim: ClaimView): boolean => claim.blocking && !claim.approved;

/**
 * Does the idea itself (not a dish) still need a person's "Đồng ý"? The API puts the planner's flag
 * (`concept_human_review`) and the person's decision (`concept_review`) in `validation_report`;
 * `validation_status` alone is not enough (it is also "human_review" when only a dish is flagged).
 */
export function ideaNeedsReview(report: { [key: string]: unknown } | null | undefined): boolean {
  return Boolean(report?.concept_human_review) && !report?.concept_review;
}

/** Longest reason shown (the API keeps at most 200 characters; this guards an older or odd report). */
const IDEA_REASON_MAX = 200;

/**
 * Why the AI doubts the idea, as the model wrote it in `validation_report.concept_review_reason`.
 * It is model text: only a string counts, squeezed to one line and capped, and the page renders it as
 * plain text. Null when the AI gave no reason (older drafts, or it left it out).
 */
export function ideaReviewReason(report: { [key: string]: unknown } | null | undefined): string | null {
  const raw = report?.concept_review_reason;
  if (typeof raw !== "string") return null;
  const line = raw.split(/\s+/).filter(Boolean).join(" ").slice(0, IDEA_REASON_MAX);
  return line || null;
}

export interface GateInput {
  claims: ClaimView[];
  ideaPending: boolean;
  renderStatus: RenderStatus | null | undefined;
}

/** Every reason "Dựng video" is locked, in words shown right under the button (never a tooltip). */
export function renderBlockers({ claims, ideaPending, renderStatus }: GateInput): string[] {
  const reasons: string[] = [];
  const unconfirmed = claims.filter(isUnconfirmedClaim).length;
  if (unconfirmed > 0) reasons.push(`Còn ${unconfirmed} món cần xác nhận ở trên`);
  if (ideaPending) reasons.push("Cần bấm “Đồng ý” cho ý tưởng ở trên");
  if (renderStatus && IN_FLIGHT_STATUSES.includes(renderStatus)) {
    reasons.push("Video đang được dựng, xem ở bước Dựng & tải");
  }
  if (renderStatus === "awaiting_human_review" || renderStatus === "approved") {
    reasons.push("Video đã dựng xong, xem ở bước Dựng & tải");
  }
  return reasons;
}
