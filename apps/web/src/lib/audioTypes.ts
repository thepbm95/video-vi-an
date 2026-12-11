// Pure helpers (kept out of api.ts so component tests that mock the API keep them real).

export const ACCEPTED_AUDIO_EXTENSIONS = [".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"] as const;

const AUDIO_MIME_BY_EXTENSION: Record<string, string> = {
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
  ".m4a": "audio/mp4",
  ".aac": "audio/aac",
  ".ogg": "audio/ogg",
  ".flac": "audio/flac",
};

const ACCEPTED_AUDIO_MIME = new Set([
  "audio/mpeg",
  "audio/mp3",
  "audio/wav",
  "audio/x-wav",
  "audio/wave",
  "audio/mp4",
  "audio/x-m4a",
  "audio/aac",
  "audio/ogg",
  "audio/flac",
]);

/** Content type the music upload route accepts for this file, or null when it is not allowed. */
export function getMusicMimeType(file: File): string | null {
  const type = file.type ? file.type.toLowerCase().split(";")[0].trim() : "";
  if (ACCEPTED_AUDIO_MIME.has(type)) return type;
  const name = file.name.toLowerCase();
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? AUDIO_MIME_BY_EXTENSION[name.slice(dot)] ?? null : null;
}

// Voice samples and recordings accept everything music does plus webm (browser recordings).
export const ACCEPTED_VOICE_EXTENSIONS = [...ACCEPTED_AUDIO_EXTENSIONS, ".webm"] as const;

export function getVoiceMimeType(file: File): string | null {
  const music = getMusicMimeType(file);
  if (music) return music;
  const type = file.type ? file.type.toLowerCase().split(";")[0].trim() : "";
  if (type === "audio/webm" || file.name.toLowerCase().endsWith(".webm")) return "audio/webm";
  return null;
}
