import { friendlyError, type FriendlyMessage } from "@/lib/labels";

const VIETNAMESE = /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i;

/**
 * `friendlyError` + câu chữ nhân viên đọc được: lỗi mạng của trình duyệt ("Failed to fetch", "network") là
 * tiếng Anh, không có mã lỗi: dùng câu thay thế. Câu của máy chủ (tiếng Việt) và câu theo mã lỗi giữ nguyên.
 */
export function staffError(err: unknown, fallback: string): FriendlyMessage {
  const message = friendlyError(err, fallback);
  const coded = typeof err === "object" && err !== null && typeof (err as { code?: unknown }).code === "string";
  if (message.text === fallback || message.menuLink || coded || VIETNAMESE.test(message.text)) return message;
  return { text: fallback, menuLink: false };
}
