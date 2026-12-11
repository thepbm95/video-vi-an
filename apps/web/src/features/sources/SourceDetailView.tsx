"use client";

import React, { useEffect, useState, useRef, useCallback } from "react";
import Link from "next/link";
import {
  getSourceDetail,
  analyzeSource,
  type SourceDetail,
} from "@/lib/api";
import { useRouteId } from "@/lib/useRouteId";
import { friendlyError, platformLabel, sourceQualityLabel } from "@/lib/labels";
import {
  ArrowLeft,
  RefreshCw,
  ShieldCheck,
  Scissors,
  AlertCircle,
} from "lucide-react";
import { Spinner } from "@/components/Spinner";

interface SourceDetailViewProps {
  sourceId: string;
}

export default function SourceDetailView({ sourceId }: SourceDetailViewProps) {
  const effectiveSourceId = useRouteId(sourceId);
  const [source, setSource] = useState<SourceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Video player state
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [currentTimeSec, setCurrentTimeSec] = useState<number>(0);
  const [activeSceneId, setActiveSceneId] = useState<string | null>(null);

  // Analyze state
  const [analyzing, setAnalyzing] = useState(false);
  const [analyzeMessage, setAnalyzeMessage] = useState<string | null>(null);

  const fetchDetail = useCallback(async () => {
    if (!effectiveSourceId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await getSourceDetail(effectiveSourceId);
      setSource(data);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Không thể tải chi tiết nguồn clip"
      );
    } finally {
      setLoading(false);
    }
  }, [effectiveSourceId]);

  useEffect(() => {
    fetchDetail();
  }, [fetchDetail]);

  const handleAnalyze = async () => {
    if (!effectiveSourceId) return;
    setAnalyzing(true);
    setAnalyzeMessage(null);
    try {
      await analyzeSource(effectiveSourceId);
      setAnalyzeMessage("Đã gửi yêu cầu phân tích lại cảnh, đang xử lý.");
    } catch (err) {
      setAnalyzeMessage(
        friendlyError(err, "Chưa gửi được yêu cầu phân tích. Thử lại sau.").text
      );
    } finally {
      setAnalyzing(false);
    }
  };

  const formatTime = (ms: number) => {
    const totalSecs = Math.floor(ms / 1000);
    const mins = Math.floor(totalSecs / 60);
    const secs = totalSecs % 60;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  };

  const seekToMs = (ms: number, sceneId?: string) => {
    const sec = ms / 1000;
    setCurrentTimeSec(sec);
    if (videoRef.current) {
      videoRef.current.currentTime = sec;
    }
    if (sceneId) {
      setActiveSceneId(sceneId);
    }
  };

  const totalDurationMs = source?.duration_ms || (source?.scenes?.length ? Math.max(...source.scenes.map(s => s.end_ms)) : 30000);

  if (loading) {
    return <Spinner label="Đang tải thông tin chi tiết video và các cảnh quay..." />;
  }

  if (error || !source) {
    return (
      <div role="alert" className="p-8 rounded-2xl bg-red-950/40 border border-red-800 text-center max-w-lg mx-auto my-12">
        <p className="text-red-300 text-sm mb-4">{error || "Không tìm thấy clip"}</p>
        <Link
          href="/sources"
          className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Quay lại danh mục nguồn</span>
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-8">
      {/* Back button & top meta */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <Link
          href="/sources"
          className="inline-flex items-center gap-2 text-sm text-slate-400 hover:text-white transition-colors"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Quay lại danh mục nguồn</span>
        </Link>

        <button
          onClick={handleAnalyze}
          disabled={analyzing}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 disabled:opacity-[0.48] text-white font-medium text-sm transition-colors shadow-md shadow-orange-600/20"
        >
          <RefreshCw className={`w-4 h-4 ${analyzing ? "animate-spin" : ""}`} />
          <span>Phân tích lại cảnh</span>
        </button>
      </div>

      {analyzeMessage && (
        <div className="p-3.5 rounded-xl border border-orange-500/30 text-orange-300 text-sm flex items-center justify-between">
          <span>{analyzeMessage}</span>
          <button
            onClick={() => setAnalyzeMessage(null)}
            className="text-slate-400 hover:text-white text-xs"
          >
            Đóng
          </button>
        </div>
      )}

      {source.last_error && (
        <div
          role="alert"
          className="p-4 rounded-xl bg-red-950/40 border border-red-800 text-red-300 text-sm flex items-start gap-3 shadow-md"
        >
          <AlertCircle className="w-5 h-5 text-red-400 shrink-0 mt-0.5" />
          <div className="space-y-1">
            <h4 className="font-bold text-red-200">Lỗi phân tích nguồn clip</h4>
            <p className="text-xs text-red-300/90 leading-relaxed">{source.last_error}</p>
          </div>
        </div>
      )}

      {/* Main Video & Timeline Section */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
        {/* Left 2 Cols: Player with Timeline Markers */}
        <div className="lg:col-span-2 space-y-4">
          <div className="rounded-2xl bg-black border border-slate-800 overflow-hidden shadow-2xl relative aspect-[9/16] h-[70vh] w-[calc(70vh*9/16)] max-w-full mx-auto flex items-center justify-center">
            <video
              ref={videoRef}
              data-testid="video-player"
              src={source.media_url || `/api/media/${source.id}`}
              controls
              onTimeUpdate={(e) => setCurrentTimeSec(e.currentTarget.currentTime)}
              className="w-full h-full object-contain"
            />
          </div>

          {/* Interactive Timeline Bar with Scene Markers */}
          <div className="p-4 rounded-2xl border border-slate-800 space-y-3">
            <div className="flex items-center justify-between text-xs text-slate-400">
              <span className="font-semibold text-white">
                Thời gian: {formatTime(currentTimeSec * 1000)}
              </span>
              <span>Tổng: {formatTime(totalDurationMs)}</span>
            </div>

            {/* Timeline progress container */}
            <div className="relative h-7 bg-slate-900 rounded-lg p-1 border border-slate-700/80 flex items-center">
              {/* Scene Markers */}
              {source.scenes?.map((scene, idx) => {
                const leftPercent = (scene.start_ms / totalDurationMs) * 100;
                const widthPercent = ((scene.end_ms - scene.start_ms) / totalDurationMs) * 100;

                return (
                  <button
                    key={scene.id}
                    data-testid="timeline-scene-marker"
                    onClick={() => seekToMs(scene.start_ms, scene.id)}
                    title={`Cảnh ${idx + 1}: ${formatTime(scene.start_ms)} - ${formatTime(scene.end_ms)}`}
                    style={{
                      left: `${leftPercent}%`,
                      width: `${Math.max(widthPercent, 2)}%`,
                    }}
                    className={`absolute h-5 rounded transition-all text-xs font-bold flex items-center justify-center overflow-hidden border ${
                      activeSceneId === scene.id
                        ? "bg-orange-500/80 border-orange-300 text-white z-10 shadow-md shadow-orange-500/40"
                        : "bg-slate-700/70 hover:bg-slate-600 border-slate-600 text-slate-300"
                    }`}
                  >
                    #{idx + 1}
                  </button>
                );
              })}
            </div>
            <p className="text-xs text-slate-500">
              Mẹo: Bấm trực tiếp vào các mốc cảnh trên thanh thời gian để tua nhanh tới thời điểm bắt đầu cảnh quay.
            </p>
          </div>

          {/* Caption & Metadata */}
          <div className="p-5 rounded-2xl border border-slate-800 space-y-3">
            <h1 className="text-xl font-bold text-white leading-snug">
              {source.caption || "Clip không có chú thích"}
            </h1>
            <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400">
              <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 font-medium">
                Nền tảng: {platformLabel(source.platform)}
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 font-medium">
                Chất lượng: {sourceQualityLabel(source.source_quality)}
              </span>
              <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 font-medium">
                Số cảnh phát hiện: {source.scene_count}
              </span>
            </div>
          </div>
        </div>

        {/* Right 1 Col: Scene Breakdown */}
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold text-white flex items-center gap-2">
              <Scissors className="w-4 h-4 text-orange-400" />
              <span>Phân đoạn cảnh ({source.scenes?.length || 0})</span>
            </h2>
          </div>

          <div className="space-y-3 max-h-[720px] overflow-y-auto pr-1">
            {source.scenes?.map((scene, idx) => (
              <div
                key={scene.id}
                onClick={() => seekToMs(scene.start_ms, scene.id)}
                className={`p-3.5 rounded-xl border transition-all cursor-pointer ${
                  activeSceneId === scene.id
                    ? "bg-slate-800 border-orange-500/60 shadow-md"
                    : "border-slate-800 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center justify-between text-xs mb-2">
                  <span className="font-bold text-orange-400">Cảnh #{idx + 1}</span>
                  <span className="font-mono text-slate-400 bg-slate-900 px-2 py-0.5 rounded">
                    {formatTime(scene.start_ms)} - {formatTime(scene.end_ms)}
                  </span>
                </div>

                {/* Keyframe thumbnail if present */}
                {scene.keyframe_urls?.length > 0 && (
                  <div className="aspect-[9/16] w-32 max-w-full bg-slate-900 rounded-lg overflow-hidden mb-2 border border-slate-800">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      src={scene.keyframe_urls[0]}
                      alt={`Keyframe cảnh ${idx + 1}`}
                      className="w-full h-full object-cover"
                      onError={(e) => {
                        (e.currentTarget as HTMLElement).style.display = "none";
                      }}
                    />
                  </div>
                )}

                {/* Transcript text */}
                <p className="text-xs text-slate-300 line-clamp-2 leading-relaxed">
                  {scene.transcript || "Không có phụ đề nhận diện"}
                </p>

                {/* Crop safe badge */}
                {scene.crop_safe && (
                  <div className="mt-2.5 flex items-center gap-1.5 text-xs font-medium text-emerald-400">
                    <ShieldCheck className="w-3.5 h-3.5" />
                    <span>An toàn cắt dọc 9:16</span>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
