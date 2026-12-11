"use client";

import React, { useEffect, useState, useMemo, useCallback, useRef } from "react";
import Link from "next/link";
import {
  getSources,
  syncSources,
  importSource,
  getSettings,
  computeFileHash,
  getMimeTypeForFile,
  ACCEPTED_VIDEO_EXTENSIONS,
  ApiError,
  type SourceOut,
} from "@/lib/api";
import {
  Film,
  RefreshCw,
  Search,
  CheckCircle2,
  AlertCircle,
  Clock,
  Layers,
  ChevronRight,
  ExternalLink,
  Upload,
  AlertTriangle,
  X,
  FileVideo,
  type LucideIcon,
} from "lucide-react";
import { Spinner } from "@/components/Spinner";
import { platformLabel, sourceQualityLabel } from "@/lib/labels";

export interface UploadItem {
  id: string;
  file: File;
  status: "pending" | "uploading" | "queued" | "duplicate" | "error";
  jobId?: string;
  errorMessage?: string;
  hash?: string;
  duplicateOf?: string;
}

const STATUS_BADGES: Record<string, { Icon: LucideIcon; label: string; tone: string; spin?: boolean }> = {
  eligible: { Icon: CheckCircle2, label: "Sẵn sàng dựng", tone: "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20" },
  analyzing: { Icon: RefreshCw, label: "Đang phân tích", tone: "bg-amber-500/10 text-amber-400 border border-amber-500/20", spin: true },
  failed: { Icon: AlertCircle, label: "Lỗi xử lý", tone: "bg-red-500/10 text-red-400 border border-red-500/20" },
  indexed: { Icon: Layers, label: "Sẵn sàng tìm cảnh", tone: "bg-blue-500/10 text-blue-400 border border-blue-500/20" },
};

const getStatusBadge = (status: string) => {
  const { Icon, label, tone, spin } = STATUS_BADGES[status] ?? {
    Icon: Clock,
    label: status,
    tone: "bg-slate-800 text-slate-300 border border-slate-700",
  };
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold ${tone}`}>
      <Icon className={`w-3.5 h-3.5${spin ? " animate-spin" : ""}`} />
      <span>{label}</span>
    </span>
  );
};

export default function SourcesListView() {
  const [sources, setSources] = useState<SourceOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [selectedPlatform, setSelectedPlatform] = useState<string>("");
  const [selectedStatus, setSelectedStatus] = useState<string>("");
  const [searchTerm, setSearchTerm] = useState<string>("");

  // Syncing state
  const [syncing, setSyncing] = useState(false);
  const [syncMessage, setSyncMessage] = useState<string | null>(null);

  // Upload state
  const [uploadQueue, setUploadQueue] = useState<UploadItem[]>([]);
  const [isProcessingUploads, setIsProcessingUploads] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [maxVideoBytes, setMaxVideoBytes] = useState<number | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const isProcessingRef = useRef(false);
  const seenHashesRef = useRef<Map<string, string>>(new Map());

  // Fetch settings to get upload_max_video_bytes if available
  useEffect(() => {
    try {
      const res = getSettings?.();
      if (res && typeof res.then === "function") {
        res
          .then((settings) => {
            if (settings?.effective?.upload_max_video_bytes) {
              setMaxVideoBytes(Number(settings.effective.upload_max_video_bytes));
            }
          })
          .catch(() => {
            // Optional setting; server will validate if missing
          });
      }
    } catch {
      // Optional setting
    }
  }, []);

  const fetchSourcesList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getSources({ limit: 100 });
      setSources(res.items || []);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Không thể tải danh sách nguồn clip"
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchSourcesList();
  }, [fetchSourcesList]);

  const handleSync = async () => {
    setSyncing(true);
    setSyncMessage(null);
    try {
      await syncSources();
      setSyncMessage("Đã đưa vào hàng đợi đồng bộ nguồn clip");
      fetchSourcesList();
    } catch (err) {
      setSyncMessage(
        err instanceof Error ? err.message : "Lỗi khi kích hoạt đồng bộ nguồn"
      );
    } finally {
      setSyncing(false);
    }
  };

  const uploadQueueRef = useRef<UploadItem[]>([]);

  const updateQueueItem = useCallback((id: string, patch: Partial<UploadItem>) => {
    uploadQueueRef.current = uploadQueueRef.current.map((item) =>
      item.id === id ? { ...item, ...patch } : item
    );
    setUploadQueue([...uploadQueueRef.current]);
  }, []);

  // Process the upload queue sequentially from the latest state in ref
  const triggerProcessor = useCallback(async () => {
    if (isProcessingRef.current) return;
    isProcessingRef.current = true;
    setIsProcessingUploads(true);

    let hadSuccessfulUpload = false;

    try {
      while (true) {
        // Always pick the next pending item from the live queue ref
        const nextItem = uploadQueueRef.current.find((it) => it.status === "pending");
        if (!nextItem) {
          break;
        }

        const itemId = nextItem.id;
        const file = nextItem.file;

        // 1. Check supported media type
        const mimeType = getMimeTypeForFile(file);
        if (!mimeType) {
          updateQueueItem(itemId, {
            status: "error",
            errorMessage: `Loại tệp không được hỗ trợ. Chấp nhận: ${ACCEPTED_VIDEO_EXTENSIONS.join(", ")}.`,
          });
          continue;
        }

        // 2. Check maximum size limit if known
        if (maxVideoBytes && file.size > maxVideoBytes) {
          updateQueueItem(itemId, {
            status: "error",
            errorMessage: `Tệp lớn hơn giới hạn cho phép của hệ thống.`,
          });
          continue;
        }

        // 3. Mark uploading & compute SHA-256 for de-duplication
        updateQueueItem(itemId, { status: "uploading" });

        let hash = "";
        try {
          hash = await computeFileHash(file);
        } catch {
          // If hash calculation fails in browser, proceed without client de-dupe
        }

        // Check if hash matches an earlier file in this session/batch
        if (hash && seenHashesRef.current.has(hash)) {
          const originalFile = seenHashesRef.current.get(hash);
          updateQueueItem(itemId, {
            status: "duplicate",
            hash,
            duplicateOf: originalFile,
            errorMessage: `Bị bỏ qua vì trùng nội dung với tệp "${originalFile}"`,
          });
          continue;
        }

        // 4. Send upload request to API
        try {
          const job = await importSource(file, {
            caption: file.name.replace(/\.[^/.]+$/, ""),
            contentType: mimeType,
          });

          if (hash) {
            seenHashesRef.current.set(hash, file.name);
          }

          updateQueueItem(itemId, {
            status: "queued",
            jobId: job.id,
            hash,
          });
          hadSuccessfulUpload = true;
        } catch (err) {
          const errorText =
            err instanceof ApiError
              ? err.message
              : err instanceof Error
              ? err.message
              : "Lỗi tải lên máy chủ";

          updateQueueItem(itemId, {
            status: "error",
            errorMessage: errorText,
          });
        }
      }
    } finally {
      isProcessingRef.current = false;
      setIsProcessingUploads(false);

      if (hadSuccessfulUpload) {
        await fetchSourcesList();
      }
    }
  }, [maxVideoBytes, fetchSourcesList, updateQueueItem]);

  const queueFiles = useCallback(
    (files: File[]) => {
      if (!files.length) return;

      const newItems: UploadItem[] = files.map((file, idx) => ({
        id: `${file.name}-${file.size}-${Date.now()}-${idx}`,
        file,
        status: "pending",
      }));

      uploadQueueRef.current = [...uploadQueueRef.current, ...newItems];
      setUploadQueue([...uploadQueueRef.current]);

      triggerProcessor();
    },
    [triggerProcessor]
  );

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files.length > 0) {
      const files = Array.from(e.target.files);
      queueFiles(files);
      e.target.value = "";
    }
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      const files = Array.from(e.dataTransfer.files);
      queueFiles(files);
    }
  };

  const handleDragOver = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
  };

  const retryFailedUploads = () => {
    uploadQueueRef.current = uploadQueueRef.current.map((item) =>
      item.status === "error"
        ? { ...item, status: "pending" as const, errorMessage: undefined }
        : item
    );
    setUploadQueue([...uploadQueueRef.current]);
    triggerProcessor();
  };

  const clearUploadQueue = () => {
    if (!isProcessingUploads) {
      setUploadQueue([]);
      uploadQueueRef.current = [];
    }
  };

  const filteredSources = useMemo(() => {
    return sources.filter((item) => {
      if (
        selectedPlatform &&
        item.platform.toLowerCase() !== selectedPlatform.toLowerCase()
      ) {
        return false;
      }
      if (selectedStatus && item.import_status !== selectedStatus) {
        return false;
      }
      if (
        searchTerm &&
        !item.caption?.toLowerCase().includes(searchTerm.toLowerCase())
      ) {
        return false;
      }
      return true;
    });
  }, [sources, selectedPlatform, selectedStatus, searchTerm]);

  const formatDuration = (ms: number | null | undefined) => {
    if (!ms) return "00:00";
    const totalSecs = Math.floor(ms / 1000);
    const mins = Math.floor(totalSecs / 60);
    const secs = totalSecs % 60;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  };

  const formatFileSize = (bytes: number) => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  };

  const queuedCount = uploadQueue.filter((it) => it.status === "queued").length;
  const duplicateCount = uploadQueue.filter((it) => it.status === "duplicate").length;
  const errorCount = uploadQueue.filter((it) => it.status === "error").length;
  const pendingCount = uploadQueue.filter(
    (it) => it.status === "pending" || it.status === "uploading"
  ).length;

  return (
    <div
      className="space-y-5"
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      {/* Hidden File Input */}
      <input
        ref={fileInputRef}
        type="file"
        multiple
        accept="video/mp4,video/quicktime,video/webm,video/x-m4v,video/x-matroska,.mp4,.mov,.webm,.m4v,.mkv"
        className="hidden"
        onChange={handleFileSelect}
      />

      {/* Top Header & Actions */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-lg font-bold text-white">Danh sách clip</h2>
          <p className="text-sm text-slate-400 mt-1">
            Quản lý video thô từ TikTok, YouTube Shorts, camera bếp và tư liệu nội bộ
          </p>
        </div>

        <div className="flex items-center gap-3">
          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={syncing || isProcessingUploads}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 disabled:opacity-[0.48] text-white font-medium text-sm shadow-md shadow-orange-600/20 transition-all cursor-pointer"
          >
            <Upload className="w-4 h-4" />
            <span>Nhập clip từ máy</span>
          </button>

          <button
            onClick={handleSync}
            disabled={syncing}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 disabled:opacity-[0.48] text-white font-medium text-sm border border-slate-700 transition-all"
          >
            <RefreshCw className={`w-4 h-4 ${syncing ? "animate-spin" : ""}`} />
            <span>Đồng bộ nguồn</span>
          </button>
        </div>
      </div>

      {syncMessage && (
        <div className="p-3.5 rounded-xl bg-slate-800/80 border border-orange-500/30 text-orange-300 text-sm flex items-center justify-between">
          <span>{syncMessage}</span>
          <button
            onClick={() => setSyncMessage(null)}
            className="text-slate-400 hover:text-white text-xs"
          >
            Đóng
          </button>
        </div>
      )}

      {/* Upload Progress Tray */}
      {uploadQueue.length > 0 && (
        <div className="p-5 rounded-2xl bg-slate-900 border border-orange-500/30 space-y-4 shadow-lg">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-b border-slate-800 pb-3">
            <div className="flex items-center gap-2.5">
              <Upload className="w-5 h-5 text-orange-400" />
              <div>
                <h3 className="text-sm font-bold text-white">
                  Tiến độ tải clip từ máy ({queuedCount + duplicateCount + errorCount}/{uploadQueue.length})
                </h3>
                <p className="text-xs text-slate-400">
                  {isProcessingUploads
                    ? "Đang tải lần lượt từng clip…"
                    : "Đã hoàn tất đợt tải lên."}
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              {errorCount > 0 && !isProcessingUploads && (
                <button
                  onClick={retryFailedUploads}
                  className="px-3 py-1.5 rounded-lg bg-red-900/40 hover:bg-red-800/50 text-red-200 text-xs font-semibold border border-red-700/50 flex items-center gap-1.5"
                >
                  <RefreshCw className="w-3 h-3" />
                  <span>Thử lại tệp lỗi</span>
                </button>
              )}
              {!isProcessingUploads && (
                <button
                  onClick={clearUploadQueue}
                  className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white text-xs font-medium border border-slate-700 flex items-center gap-1"
                >
                  <X className="w-3.5 h-3.5" />
                  <span>Xóa danh sách tải</span>
                </button>
              )}
            </div>
          </div>

          {/* Quick counters */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {queuedCount > 0 && (
              <span className="px-2.5 py-1 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 font-medium">
                ✓ {queuedCount} đã xếp hàng
              </span>
            )}
            {duplicateCount > 0 && (
              <span className="px-2.5 py-1 rounded-full bg-amber-500/10 text-amber-400 border border-amber-500/20 font-medium">
                ⚠ {duplicateCount} tệp trùng đã có
              </span>
            )}
            {errorCount > 0 && (
              <span className="px-2.5 py-1 rounded-full bg-red-500/10 text-red-400 border border-red-500/20 font-medium">
                ✕ {errorCount} lỗi
              </span>
            )}
            {pendingCount > 0 && (
              <span className="px-2.5 py-1 rounded-full bg-blue-500/10 text-blue-400 border border-blue-500/20 font-medium">
                ⏳ {pendingCount} đang xử lý
              </span>
            )}
          </div>

          {/* Item List */}
          <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
            {uploadQueue.map((item) => (
              <div
                key={item.id}
                className="p-3 rounded-xl border border-slate-800 flex items-center justify-between text-xs gap-3"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <FileVideo className="w-4 h-4 text-slate-400 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-white font-medium truncate">{item.file.name}</p>
                    <p className="text-slate-400 text-xs">
                      {formatFileSize(item.file.size)}
                    </p>
                  </div>
                </div>

                <div className="shrink-0 flex items-center gap-2">
                  {item.status === "pending" && (
                    <span className="text-slate-400 flex items-center gap-1">
                      <Clock className="w-3.5 h-3.5" />
                      <span>Chờ tải...</span>
                    </span>
                  )}
                  {item.status === "uploading" && (
                    <span className="text-orange-400 flex items-center gap-1 font-medium">
                      <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      <span>Đang tải...</span>
                    </span>
                  )}
                  {item.status === "queued" && (
                    <div className="flex items-center gap-2">
                      <span className="text-emerald-400 flex items-center gap-1 font-semibold">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>Đã xếp hàng</span>
                      </span>
                      {item.jobId && (
                        <Link
                          href={`/jobs/${item.jobId}`}
                          className="text-orange-400 hover:text-orange-300 underline font-medium"
                        >
                          Xem tiến độ
                        </Link>
                      )}
                    </div>
                  )}
                  {item.status === "duplicate" && (
                    <span className="text-amber-400 flex items-center gap-1 font-medium">
                      <AlertTriangle className="w-3.5 h-3.5" />
                      <span>{item.errorMessage || "Trùng tệp đã có"}</span>
                    </span>
                  )}
                  {item.status === "error" && (
                    <span className="text-red-400 flex items-center gap-1 font-medium">
                      <AlertCircle className="w-3.5 h-3.5" />
                      <span>{item.errorMessage || "Lỗi tải lên"}</span>
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Drag & drop overlay indicator */}
      {isDragging && (
        <div className="p-8 rounded-2xl border-2 border-dashed border-orange-500 bg-orange-500/10 text-center text-orange-300 font-medium text-sm">
          Thả các tệp video clip (.mp4, .mov, .webm, .m4v, .mkv) vào đây để tải lên
        </div>
      )}

      {/* Filters bar */}
      <div className="p-4 rounded-2xl border border-slate-800 grid grid-cols-1 sm:grid-cols-3 gap-4">
        {/* Search */}
        <div className="relative">
          <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            placeholder="Tìm theo mô tả clip..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full pl-10 pr-4 py-2 rounded-xl bg-slate-900 border border-slate-700/80 text-white text-sm placeholder-slate-500 focus:outline-none focus:border-orange-500"
          />
        </div>

        {/* Platform select */}
        <div>
          <label htmlFor="platform-filter" className="sr-only">
            Lọc theo nền tảng
          </label>
          <select
            id="platform-filter"
            aria-label="Lọc theo nền tảng"
            value={selectedPlatform}
            onChange={(e) => setSelectedPlatform(e.target.value)}
            className="w-full px-3.5 py-2 rounded-xl bg-slate-900 border border-slate-700/80 text-white text-sm focus:outline-none focus:border-orange-500"
          >
            <option value="">Tất cả nền tảng</option>
            <option value="tiktok">TikTok</option>
            <option value="youtube">YouTube</option>
            <option value="instagram">Instagram</option>
            <option value="manual">Tải lên thủ công</option>
            <option value="local">Tải lên cục bộ</option>
          </select>
        </div>

        {/* Status select */}
        <div>
          <label htmlFor="status-filter" className="sr-only">
            Lọc theo trạng thái
          </label>
          <select
            id="status-filter"
            aria-label="Lọc theo trạng thái"
            value={selectedStatus}
            onChange={(e) => setSelectedStatus(e.target.value)}
            className="w-full px-3.5 py-2 rounded-xl bg-slate-900 border border-slate-700/80 text-white text-sm focus:outline-none focus:border-orange-500"
          >
            <option value="">Tất cả trạng thái</option>
            <option value="eligible">Sẵn sàng dựng</option>
            <option value="analyzing">Đang phân tích</option>
            <option value="indexed">Sẵn sàng tìm cảnh</option>
            <option value="failed">Lỗi xử lý</option>
          </select>
        </div>
      </div>

      {/* Loading state */}
      {loading && <Spinner pad="p-12" label="Đang tải danh sách nguồn clip..." />}

      {/* Error state */}
      {!loading && error && (
        <div role="alert" className="p-6 rounded-2xl bg-red-950/30 border border-red-800 text-center">
          <p className="text-red-300 text-sm mb-3">{error}</p>
          <button
            onClick={fetchSourcesList}
            className="px-4 py-2 rounded-lg bg-red-800 text-white text-xs font-semibold"
          >
            Thử lại
          </button>
        </div>
      )}

      {/* Empty state */}
      {!loading && !error && filteredSources.length === 0 && (
        <div className="p-10 text-center rounded-2xl border border-slate-800 space-y-3">
          <Film className="w-12 h-12 text-slate-600 mx-auto" />
          <h2 className="text-lg font-bold text-slate-300">Kho clip nguồn đang trống</h2>
          <p className="text-sm text-slate-500 max-w-sm mx-auto">
            Không tìm thấy clip nào phù hợp với bộ lọc hiện tại hoặc chưa có tư liệu video nào được nạp.
          </p>
        </div>
      )}

      {/* Sources Grid */}
      {!loading && !error && filteredSources.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
          {filteredSources.map((source) => (
            <div
              key={source.id}
              className="group rounded-2xl border border-slate-800 hover:border-slate-700/80 transition-all flex flex-col justify-between overflow-hidden shadow-sm hover:shadow-md"
            >
              {/* Ảnh xem trước: khung 9:16 giữ nguyên, không cắt */}
              {source.thumbnail_url ? (
                /* eslint-disable-next-line @next/next/no-img-element */
                <div className="h-56 bg-black flex items-center justify-center">
                  <img
                    src={source.thumbnail_url}
                    alt={`Ảnh xem trước: ${source.caption || "clip không có tiêu đề"}`}
                    loading="lazy"
                    className="h-full w-auto object-contain"
                  />
                </div>
              ) : null}
              <div className="p-5 space-y-3.5">
                {/* Platform & Status */}
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-bold tracking-wider px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                    {platformLabel(source.platform)}
                  </span>
                  {getStatusBadge(source.import_status)}
                </div>

                {/* Caption / Title */}
                <h2 className="text-base font-semibold text-white line-clamp-2 group-hover:text-orange-400 transition-colors">
                  {source.caption || "Clip không có tiêu đề"}
                </h2>

                {/* Meta details */}
                <div className="flex items-center gap-3 text-xs text-slate-400 pt-1 border-t border-slate-800/80">
                  <span className="flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5 text-slate-500" />
                    <span>{formatDuration(source.duration_ms)}</span>
                  </span>
                  <span className="flex items-center gap-1 font-semibold text-orange-400">
                    <Layers className="w-3.5 h-3.5" />
                    <span>{source.scene_count} cảnh</span>
                  </span>
                  <span className="px-1.5 py-0.5 rounded bg-slate-800/80 text-slate-300 text-xs">
                    {sourceQualityLabel(source.source_quality)}
                  </span>
                </div>

                {source.last_error && (
                  <p className="text-xs text-red-400 bg-red-950/40 p-2 rounded-lg border border-red-900/50">
                    {source.last_error}
                  </p>
                )}
              </div>

              {/* Action footer */}
              <div className="px-5 py-3 bg-slate-900/40 border-t border-slate-800/80 flex items-center justify-between text-xs">
                <Link
                  href={`/sources/${source.id}`}
                  className="font-medium text-orange-400 hover:text-orange-300 flex items-center gap-1 group-hover:underline"
                >
                  <span>Xem chi tiết & cảnh quay</span>
                  <ChevronRight className="w-3.5 h-3.5" />
                </Link>

                {source.url && (
                  <a
                    href={source.url}
                    target="_blank"
                    rel="noreferrer"
                    className="text-slate-400 hover:text-white"
                    title="Mở link gốc"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
