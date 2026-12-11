"use client";

import React, { useRef, useState } from "react";
import Link from "next/link";
import { Upload, CheckCircle2 } from "lucide-react";
import { importMusic, uploadMusicFile, type JobOut } from "@/lib/api";
import { getMusicMimeType, ACCEPTED_AUDIO_EXTENSIONS } from "@/lib/audioTypes";
import FilePick from "@/components/FilePick";

const MIN_RIGHTS_CHARS = 3;

interface Props {
  onQueued?: (job: JobOut) => void;
}

export default function MusicUploadForm({ onQueued }: Props) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [rightsNote, setRightsNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queued, setQueued] = useState<JobOut | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setQueued(null);

    const note = rightsNote.trim().replace(/\s+/g, " ");
    if (note.length < MIN_RIGHTS_CHARS) {
      setError("Cần ghi rõ nguồn gốc / giấy phép sử dụng nhạc trước khi tải lên.");
      return;
    }
    if (!file) {
      setError("Hãy chọn một tệp nhạc để tải lên.");
      return;
    }
    if (!getMusicMimeType(file)) {
      setError(
        `Định dạng tệp không được hỗ trợ. Chấp nhận: ${ACCEPTED_AUDIO_EXTENSIONS.join(", ")}.`
      );
      return;
    }

    setBusy(true);
    try {
      const uploaded = await uploadMusicFile(file);
      const cleanTitle = title.trim();
      const job = await importMusic({
        upload_id: uploaded.upload_id,
        ...(cleanTitle ? { title: cleanTitle } : {}),
        rights_note: rightsNote.trim(),
      });
      setQueued(job);
      onQueued?.(job);
      setFile(null);
      setTitle("");
      setRightsNote("");
      if (fileRef.current) fileRef.current.value = "";
    } catch (err) {
      setError(err instanceof Error ? err.message : "Không thể tải nhạc lên");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      aria-label="Tải nhạc mới"
      className="p-4 rounded-xl bg-slate-900 border border-slate-800 space-y-3"
    >
      <div>
        <h3 className="text-sm font-bold text-white flex items-center gap-2">
          <Upload className="w-4 h-4 text-orange-400" />
          <span>Tải nhạc mới (tuỳ chọn)</span>
        </h3>
        <p className="text-xs text-slate-400 mt-1 leading-relaxed">
          Không bắt buộc để dựng video: video xuất không nhạc, nhân viên thêm nhạc trend trong
          ứng dụng TikTok/Reels khi đăng. Chỉ tải nhạc nếu quán có giấy phép dùng nhạc đó.
        </p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div className="space-y-1">
          <label htmlFor="music-file" className="block text-xs font-medium text-slate-400">
            Tệp nhạc
          </label>
          <FilePick
            id="music-file"
            inputRef={fileRef}
            accept={ACCEPTED_AUDIO_EXTENSIONS.join(",")}
            buttonLabel="Chọn tệp nhạc"
            fileName={file?.name ?? null}
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
        </div>
        <div className="space-y-1">
          <label htmlFor="music-title" className="block text-xs font-medium text-slate-400">
            Tiêu đề
          </label>
          <input
            id="music-title"
            type="text"
            maxLength={255}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Để trống sẽ dùng tên tệp"
            className="w-full px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs focus:outline-none focus:border-orange-500"
          />
        </div>
      </div>

      <div className="space-y-1">
        <label htmlFor="music-rights" className="block text-xs font-medium text-slate-400">
          Ghi chú quyền sử dụng (bắt buộc)
        </label>
        <input
          id="music-rights"
          type="text"
          maxLength={2000}
          value={rightsNote}
          onChange={(e) => setRightsNote(e.target.value)}
          placeholder="Ví dụ: YouTube Audio Library, không cần ghi nguồn, tải <ngày>"
          className="w-full px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs focus:outline-none focus:border-orange-500"
        />
      </div>

      {error && (
        <p role="alert" className="text-xs text-red-300">
          {error}
        </p>
      )}

      {queued && (
        <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs space-y-1">
          <div className="font-semibold flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4 text-emerald-400" />
            <span>Đã nhận tệp nhạc, đang xử lý.</span>
          </div>
          <p className="text-slate-300">
            <Link
              href={`/jobs/${queued.id}`}
              className="text-orange-400 underline hover:text-orange-300 font-bold"
            >
              Xem tiến độ
            </Link>
          </p>
          <p className="text-slate-400">
            Khi xong, bản nhạc xuất hiện trong danh sách bên dưới ở trạng thái chờ duyệt.
          </p>
        </div>
      )}

      <div className="flex justify-end">
        <button
          type="submit"
          disabled={busy}
          className="px-4 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 disabled:opacity-[0.48] text-white text-xs font-bold"
        >
          {busy ? "Đang tải..." : "Tải nhạc lên"}
        </button>
      </div>
    </form>
  );
}
