"use client";

import { useEffect, useState } from "react";
import { getJobs, getSettings, type JobKind } from "@/lib/api";
import { isAiWaiting } from "@/lib/jobs";
import { friendlyText, type FriendlyMessage } from "@/lib/labels";

/**
 * Which AI the studio talks to (Claude, Codex or Antigravity) and the words that name it. The
 * server says it in `GET /api/settings` (`effective.ai_provider_label`, `ai_provider_experimental`);
 * until it is known, or when the page cannot ask, the text names Claude (the default AI).
 */
export interface AiProviderInfo {
  name: string;
  label: string;
  experimental: boolean;
}

export const DEFAULT_AI_PROVIDER: AiProviderInfo = { name: "claude", label: "Claude", experimental: false };

export const EXPERIMENTAL_TAG = "thử nghiệm";

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** The provider named by a `/api/settings` answer; anything unreadable gives the default. */
export function providerFromSettings(settings: unknown): AiProviderInfo {
  const effective = isRecord(settings) ? settings["effective"] : null;
  if (!isRecord(effective)) return DEFAULT_AI_PROVIDER;
  const name = effective["ai_provider"];
  const label = effective["ai_provider_label"];
  if (typeof name !== "string" || typeof label !== "string" || !label.trim()) return DEFAULT_AI_PROVIDER;
  return { name, label: label.trim(), experimental: effective["ai_provider_experimental"] === true };
}

/** "Claude", or "Codex (thử nghiệm)" for an AI still on trial. */
export function aiDisplayName(info: AiProviderInfo): string {
  return info.experimental ? `${info.label} (${EXPERIMENTAL_TAG})` : info.label;
}

/** The amber badge of a job that waits for the AI. */
export const aiWaitingBadge = (info: AiProviderInfo): string => `Đang chờ ${info.label}`;

/** Shown when the server gave no wording of its own for a wait. */
export const aiWaitFallback = (info: AiProviderInfo): string =>
  `AI đang chờ tài khoản ${info.label}. Hệ thống sẽ tự chạy lại; nếu đã đổi sang tài khoản khác, bấm Thử lại ngay.`;

/** Wording of the provider notices (nhan-B.md mục H); {provider} is the AI's name. */
export const AI_NOTICE = {
  limitWait: (info: AiProviderInfo) => ({
    title: `Chờ hạn mức ${info.label}`,
    text: `${info.label} tạm hết lượt, máy sẽ tự chạy lại sau.`,
  }),
  notLoggedIn: (info: AiProviderInfo) => ({
    title: `${info.label} chưa đăng nhập`,
    text: `Tài khoản ${info.label} chưa đăng nhập. Vào Cài đặt kiểm tra.`,
  }),
  timedOut: (info: AiProviderInfo) => ({
    title: `${info.label} quá thời gian`,
    text: `${info.label} xử lý quá lâu. Hãy bấm thử lại.`,
  }),
  connected: (info: AiProviderInfo) => ({
    title: `Kết nối ${info.label} ổn`,
    text: `Đã kết nối được ${info.label}, sẵn sàng viết kịch bản.`,
  }),
  notConnected: (info: AiProviderInfo) => ({
    title: `Chưa nối được ${info.label}`,
    text: `Không liên lạc được ${info.label}. Hãy kiểm tra lại kết nối.`,
  }),
};

/** Why an AI step failed or is waiting, in the four cases staff can act on. */
export type AiErrorKind = "limit" | "login" | "timeout" | "other";

/**
 * The kind of a backend reason: a job's `wait_reason` ("claude_usage_limit", "codex_login", "ai_usage_limit"; ai/base.py
 * `wait_reason_for`) or the name of the provider error ("ProviderTimeout", "ClaudeTimeoutError", "AgyTimeoutError").
 * Anything else, or nothing, is "other".
 */
export function aiErrorKind(reason: string | null | undefined): AiErrorKind {
  const text = (reason ?? "").toLowerCase();
  if (/usage_?limit/.test(text)) return "limit";
  if (/login|notloggedin/.test(text)) return "login";
  if (/timeout/.test(text)) return "timeout";
  return "other";
}

/**
 * What to tell staff when the AI could not answer: the existing title of each notice (AI_NOTICE) and a sentence that says what
 * to do next, with the name of the AI in use (Claude, Codex, Antigravity). Wording written by Hydrogen (H3), approved by Opus.
 */
export function aiErrorNotice(
  info: AiProviderInfo,
  reason: string | null | undefined,
  state: "waiting" | "failed" = "failed"
): { title: string; text: string } {
  const name = info.label;
  switch (aiErrorKind(reason)) {
    case "limit":
      // A waiting job runs again by itself; a failed job does not, so it only says when to try again.
      return {
        title: AI_NOTICE.limitWait(info).title,
        text:
          state === "waiting"
            ? `${name} tạm hết lượt dùng. Hãy đợi một lúc để máy tự chạy lại, hoặc kiểm tra tài khoản ${name} rồi bấm Thử lại.`
            : `${name} tạm hết lượt dùng. Đợi tới giờ mở lại lượt rồi bấm Thử lại.`,
      };
    case "login":
      return {
        title: AI_NOTICE.notLoggedIn(info).title,
        text: `Tài khoản ${name} chưa đăng nhập trên máy. Hãy đăng nhập lại ${name} rồi bấm Thử lại.`,
      };
    case "timeout":
      return {
        title: AI_NOTICE.timedOut(info).title,
        text: `${name} trả lời quá lâu. Hãy bấm Thử lại; nếu vẫn chậm, thử rút gọn nội dung yêu cầu rồi thử lại.`,
      };
    default:
      return {
        title: `${name} gặp trục trặc`,
        text: `${name} gặp trục trặc khi xử lý. Hãy bấm Thử lại, hoặc kiểm tra lại mạng và tài khoản ${name}.`,
      };
  }
}

/**
 * The notice of a job that waits for the AI, from its `wait_reason` code. Only the kinds staff can act on
 * (limit, login, timeout) give one; another or a missing code gives null, so the server's own sentence stays.
 */
export function aiWaitNotice(info: AiProviderInfo, reason: string | null | undefined): { title: string; text: string } | null {
  return aiErrorKind(reason) === "other" ? null : aiErrorNotice(info, reason, "waiting");
}

/** The notice of a FAILED job whose failure came from the AI (error_code); same kinds as aiWaitNotice. */
export function aiFailureNotice(info: AiProviderInfo, code: string | null | undefined): { title: string; text: string } | null {
  return aiErrorKind(code) === "other" ? null : aiErrorNotice(info, code, "failed");
}

/**
 * What staff read for a failed job: the notice of its `error_code` kind (the same kinds as aiWaitNotice)
 * when the failure came from the AI; otherwise the job's own sentence, in friendly words, or the fallback.
 */
export function aiFailureMessage(
  info: AiProviderInfo,
  job: { error_code?: string | null; last_error?: string | null },
  fallback: string
): FriendlyMessage {
  const notice = aiFailureNotice(info, job.error_code);
  return notice ? { text: notice.text, menuLink: false } : friendlyText(job.last_error, fallback);
}

export const CHECK_CONNECTION_LABEL = "Kiểm tra kết nối";

/** The three AIs staff can pick in Cài đặt, names as the server stores them (`ai_provider`); Claude is the proven default. */
export const AI_PROVIDER_OPTIONS: readonly AiProviderInfo[] = [
  DEFAULT_AI_PROVIDER,
  { name: "codex", label: "Codex", experimental: true },
  { name: "agy", label: "Antigravity", experimental: true },
];

/** Why the choice of AI is locked while an AI job is in flight. */
export const AI_LOCK_TEXT = "AI đang làm việc khác, hãy đổi nguồn sau khi xong.";

/** Job kinds whose worker builds its AI from the setting: writing and revising scripts, and the editorial check. */
const AI_JOB_KINDS: readonly JobKind[] = ["concept_generate", "editorial_qc"];
const IN_FLIGHT_PAGE = 50;

/**
 * How many AI jobs are running or queued right now. A queued job that waits for the AI's usage limit
 * (`isAiWaiting`) is not counted: it has not called the AI yet, and switching to another AI is the way out.
 * Throws when the server cannot be asked; the caller must not guess.
 */
export async function countAiJobsInFlight(): Promise<number> {
  const counts = await Promise.all(
    AI_JOB_KINDS.flatMap((kind) => [
      getJobs({ kind, status: "running", limit: IN_FLIGHT_PAGE }).then((page) => page.items.length),
      getJobs({ kind, status: "queued", limit: IN_FLIGHT_PAGE }).then(
        (page) => page.items.filter((job) => !isAiWaiting(job)).length
      ),
    ])
  );
  return counts.reduce((sum, n) => sum + n, 0);
}

/** The result of "Kiểm tra kết nối" in staff words: heading, the server's sentence (filtered) and
 *  the quality note when the AI cannot read pictures. */
export function healthView(health: {
  label: string;
  experimental: boolean;
  ok: boolean;
  detail: string;
  note?: string | null;
}): { title: string; detail: string; note: string | null; ok: boolean } {
  const info: AiProviderInfo = { name: "", label: health.label, experimental: health.experimental };
  const base = health.ok ? AI_NOTICE.connected(info) : AI_NOTICE.notConnected(info);
  return {
    ok: health.ok,
    title: health.experimental ? `${base.title} (${EXPERIMENTAL_TAG})` : base.title,
    detail: friendlyText(health.detail, base.text).text,
    note: health.note ? friendlyText(health.note, "").text || null : null,
  };
}

/* ---- the page-wide answer ---- */

const TTL_MS = 30_000;
let cached: { at: number; info: AiProviderInfo } | null = null;
let inflight: Promise<AiProviderInfo> | null = null;

/** Forget the stored answer (after the owner changed the provider, and in tests). */
export function resetAiProviderCache(): void {
  cached = null;
  inflight = null;
}

/** Asks the server once per 30 s; any failure gives the default (Claude). Never throws. */
export async function loadAiProvider(): Promise<AiProviderInfo> {
  if (cached && Date.now() - cached.at < TTL_MS) return cached.info;
  if (!inflight) {
    inflight = (async () => {
      try {
        const info = providerFromSettings(await getSettings());
        cached = { at: Date.now(), info };
        return info;
      } catch {
        return DEFAULT_AI_PROVIDER;
      } finally {
        inflight = null;
      }
    })();
  }
  return inflight;
}

/**
 * The provider's name for wait notices. Asks the server only when `enabled` (a wait is on screen),
 * so a page without waits makes no extra request; Claude until the answer arrives.
 */
export function useAiProvider(enabled = true): AiProviderInfo {
  const [info, setInfo] = useState<AiProviderInfo>(cached?.info ?? DEFAULT_AI_PROVIDER);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    void loadAiProvider().then((value) => {
      if (!cancelled) setInfo(value);
    });
    return () => {
      cancelled = true;
    };
  }, [enabled]);
  return info;
}
