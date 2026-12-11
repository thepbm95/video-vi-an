"use client";

import React, { useState } from "react";
import { searchScenes, type SceneHitOut } from "@/lib/api";
import { friendlyError } from "@/lib/labels";
import {
  Search,
  Sparkles,
  RefreshCw,
  Film,
  AlertCircle,
  ExternalLink,
  Filter,
} from "lucide-react";
import { Spinner } from "@/components/Spinner";

const SAMPLE_QUERIES = [
  "cảnh rót nước mắm chấm nem giòn rụm",
  "đầu bếp xào bò lửa lớn chảo gang",
  "cận cảnh khói bốc nghi ngút từ bát phở bò tái lăn",
  "khách hàng mỉm cười gật đầu khi thưởng thức món ăn",
  "không gian quán ấm cúng ánh đèn vàng buổi tối",
];

export default function SceneSearchView() {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SceneHitOut[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [showFilters, setShowFilters] = useState(false);
  const [tag, setTag] = useState("");
  const [dish, setDish] = useState("");
  const [minDurationSec, setMinDurationSec] = useState("");
  const [maxDurationSec, setMaxDurationSec] = useState("");
  const [maxRecentUses, setMaxRecentUses] = useState("");

  const handleSearch = async (searchQuery: string) => {
    const q = searchQuery.trim();
    if (!q) return;

    setLoading(true);
    setError(null);
    try {
      const minDurationMs = minDurationSec ? Math.round(Number(minDurationSec) * 1000) : undefined;
      const maxDurationMs = maxDurationSec ? Math.round(Number(maxDurationSec) * 1000) : undefined;
      const recentUses = maxRecentUses !== "" ? Number(maxRecentUses) : undefined;

      const results = await searchScenes({
        q,
        limit: 20,
        tag: tag.trim() || undefined,
        dish: dish.trim() || undefined,
        min_duration_ms: minDurationMs,
        max_duration_ms: maxDurationMs,
        max_recent_uses: recentUses,
      });
      setHits(results);
    } catch (err) {
      setError(friendlyError(err, "Chưa tìm được cảnh lúc này. Thử lại sau.").text);
    } finally {
      setLoading(false);
    }
  };

  const handleQuickChip = (sampleQ: string) => {
    setQuery(sampleQ);
    handleSearch(sampleQ);
  };

  const formatTime = (ms: number) => {
    const totalSecs = Math.floor(ms / 1000);
    const mins = Math.floor(totalSecs / 60);
    const secs = totalSecs % 60;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  };

  return (
    <div className="space-y-8 max-w-5xl mx-auto">
      {/* Title */}
      <div className="text-center space-y-2">
        <h2 className="text-xl font-extrabold text-white tracking-tight">Tìm cảnh theo mô tả</h2>
        <p className="text-sm text-slate-400 max-w-xl mx-auto">
          Mô tả hành động, món ăn, cảm xúc hoặc không gian bạn muốn tìm. Trí tuệ nhân tạo sẽ quét toàn bộ kho video của nhà hàng.
        </p>
      </div>

      {/* Search Input Box */}
      <div className="p-2 rounded-2xl border border-slate-700/80 shadow-2xl flex flex-col gap-2">
        <div className="flex flex-col sm:flex-row gap-2">
          <div className="relative flex-1 flex items-center">
            <Search className="w-5 h-5 text-slate-400 absolute left-4" />
            <input
              type="text"
              placeholder="Nhập từ khóa hoặc mô tả cảnh quay bằng tiếng Việt..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSearch(query)}
              className="w-full pl-12 pr-4 py-3 bg-transparent text-white placeholder-slate-500 text-sm focus:outline-none"
            />
          </div>

          <button
            type="button"
            onClick={() => setShowFilters(!showFilters)}
            className={`inline-flex items-center gap-2 px-4 py-3 rounded-xl border text-sm font-medium transition-colors ${
              showFilters || tag || dish || minDurationSec || maxDurationSec || maxRecentUses !== ""
                ? "bg-orange-500/10 border-orange-500/30 text-orange-400"
                : "bg-slate-800 border-slate-700 text-slate-300"
            }`}
          >
            <Filter className="w-4 h-4" />
            <span>Bộ lọc</span>
          </button>

          <button
            onClick={() => handleSearch(query)}
            disabled={loading || !query.trim()}
            className="inline-flex items-center justify-center gap-2 px-6 py-3 rounded-xl bg-orange-600 hover:bg-orange-500 disabled:opacity-[0.48] text-white font-semibold text-sm shadow-lg shadow-orange-600/30 transition-all"
          >
            {loading ? (
              <RefreshCw className="w-4 h-4 animate-spin" />
            ) : (
              <Sparkles className="w-4 h-4" />
            )}
            <span>Tìm cảnh</span>
          </button>
        </div>

        {/* Filter panel */}
        {showFilters && (
          <div className="p-4 mt-2 rounded-xl bg-slate-900 border border-slate-800 grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-4 text-xs">
            <div>
              <label className="block text-slate-400 font-medium mb-1">Món ăn / Từ khóa</label>
              <input
                type="text"
                placeholder="VD: thịt kho, nem"
                value={dish}
                onChange={(e) => setDish(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-slate-800 border border-slate-700 text-white placeholder-slate-500 focus:outline-none focus:border-orange-500"
              />
            </div>

            <div>
              <label className="block text-slate-400 font-medium mb-1">Nhãn của cảnh (gõ đúng nhãn đã gắn)</label>
              <input
                type="text"
                placeholder="VD: cận cảnh món"
                value={tag}
                onChange={(e) => setTag(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-slate-800 border border-slate-700 text-white placeholder-slate-500 focus:outline-none focus:border-orange-500"
              />
            </div>

            <div>
              <label className="block text-slate-400 font-medium mb-1">Thời lượng (giây: từ - đến)</label>
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  placeholder="Min (s)"
                  value={minDurationSec}
                  onChange={(e) => setMinDurationSec(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg bg-slate-800 border border-slate-700 text-white placeholder-slate-500 focus:outline-none focus:border-orange-500"
                />
                <span className="text-slate-500">-</span>
                <input
                  type="number"
                  placeholder="Max (s)"
                  value={maxDurationSec}
                  onChange={(e) => setMaxDurationSec(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg bg-slate-800 border border-slate-700 text-white placeholder-slate-500 focus:outline-none focus:border-orange-500"
                />
              </div>
            </div>

            <div>
              <label className="block text-slate-400 font-medium mb-1">Số lần dùng gần đây tối đa</label>
              <input
                type="number"
                placeholder="VD: 0 (chưa dùng)"
                value={maxRecentUses}
                onChange={(e) => setMaxRecentUses(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-slate-800 border border-slate-700 text-white placeholder-slate-500 focus:outline-none focus:border-orange-500"
              />
            </div>
          </div>
        )}
      </div>

      {/* Suggested Vietnamese Queries Chips */}
      <div className="space-y-2">
        <span className="text-xs text-slate-400 font-medium block">
          Gợi ý câu tìm kiếm tiếng Việt mẫu:
        </span>
        <div className="flex flex-wrap gap-2">
          {SAMPLE_QUERIES.map((sampleQ) => (
            <button
              key={sampleQ}
              onClick={() => handleQuickChip(sampleQ)}
              className="text-xs px-3.5 py-1.5 rounded-xl bg-slate-800 text-slate-300 hover:text-white border border-slate-700/80 transition-all hover:border-orange-500/40 text-left"
            >
              {sampleQ}
            </button>
          ))}
        </div>
      </div>

      {/* Error display */}
      {error && (
        <div role="alert" className="p-4 rounded-xl bg-red-950/40 border border-red-800 text-red-200 text-sm flex items-center gap-3">
          <AlertCircle className="w-5 h-5 text-red-400 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Loading state */}
      {loading && <Spinner pad="p-12" label="Đang tìm cảnh phù hợp…" />}

      {/* Results Section */}
      {!loading && hits && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold text-white">
              Tìm thấy {hits.length} cảnh phù hợp
            </h2>
          </div>

          {hits.length === 0 ? (
            <div className="p-12 text-center rounded-2xl border border-slate-800 space-y-3">
              <Film className="w-10 h-10 text-slate-600 mx-auto" />
              <p className="text-slate-300 font-medium text-sm">
                Không tìm thấy cảnh quay nào khớp với mô tả
              </p>
              <p className="text-xs text-slate-500">
                Hãy thử diễn đạt lại bằng từ khóa ngắn gọn hơn hoặc chọn các gợi ý mẫu phía trên.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {hits.map((hit) => {
                const matchPercent = Math.round((hit.score || hit.similarity) * 100);

                return (
                  <div
                    key={hit.scene_id}
                    className="p-4 rounded-2xl border border-slate-800 hover:border-slate-700 transition-all space-y-3"
                  >
                    {/* Header: Score & Timecode */}
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-bold px-2 py-0.5 rounded-full bg-orange-500/15 text-orange-400 border border-orange-500/30">
                        Độ khớp: {matchPercent}%
                      </span>
                      <span className="font-mono text-slate-400 bg-slate-900 px-2 py-0.5 rounded">
                        {formatTime(hit.start_ms)} - {formatTime(hit.end_ms)}
                      </span>
                    </div>

                    {/* Keyframe thumbnail */}
                    {hit.keyframe_urls && hit.keyframe_urls.length > 0 && (
                      <div className="aspect-[9/16] w-32 max-w-full bg-slate-900 rounded-xl overflow-hidden border border-slate-800">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={hit.keyframe_urls[0]}
                          alt="Khung hình cảnh quay"
                          className="w-full h-full object-cover"
                          onError={(e) => {
                            (e.currentTarget as HTMLElement).style.display = "none";
                          }}
                        />
                      </div>
                    )}

                    {/* Transcript */}
                    <p className="text-xs text-slate-300 leading-relaxed line-clamp-3">
                      {hit.transcript || "Không có phụ đề kèm theo"}
                    </p>

                    {/* Footer link to source */}
                    <div className="pt-2 border-t border-slate-800 flex items-center justify-between text-xs">
                      <span className="text-xs text-slate-500">
                        Chất lượng AI: {Math.round((hit.quality || 0.9) * 100)}%
                      </span>
                      <a
                        href={`/sources/${hit.source_id}`}
                        className="text-orange-400 hover:underline flex items-center gap-1 font-medium"
                      >
                        <span>Xem nguồn</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
