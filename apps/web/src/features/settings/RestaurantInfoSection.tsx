"use client";

import React, { useEffect, useState } from "react";
import { MapPin, Plus, Trash2 } from "lucide-react";
import FilePick from "@/components/FilePick";
import {
  getMediaUrl,
  getRestaurantInfo,
  saveRestaurantInfo,
  uploadRestaurantMap,
  type RestaurantInfoView,
} from "@/lib/api";
import {
  friendlyError,
  RESTAURANT_BRANCHES_NOTE,
  RESTAURANT_CARD_NOTE,
  RESTAURANT_EMPTY_TEXT,
  RESTAURANT_HOTLINE_TEXT,
  RESTAURANT_INVITE_NOTE,
  RESTAURANT_MAP_MAX_BYTES,
  RESTAURANT_MAP_READY_TEXT,
  RESTAURANT_MAP_TOO_BIG_TEXT,
  RESTAURANT_MAP_TYPE_TEXT,
  RESTAURANT_MAP_TYPES,
  RESTAURANT_SAVE_NOTE,
  RESTAURANT_SAVED_TEXT,
} from "@/lib/labels";

interface BranchDraft {
  name: string;
  address: string;
}

const MAX_BRANCHES = 5; // brand/restaurant.py RestaurantDetails.branches max_length
const HOTLINE = /^[0-9 +().-]{6,20}$/;
const FIELD = "w-full mt-1 px-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-white text-sm";
const blank = (): BranchDraft => ({ name: "", address: "" });

export default function RestaurantInfoSection() {
  const [view, setView] = useState<RestaurantInfoView | null>(null);
  const [loading, setLoading] = useState(true);
  const [name, setName] = useState("");
  const [branches, setBranches] = useState<BranchDraft[]>([blank()]);
  const [hotline, setHotline] = useState("");
  const [invite, setInvite] = useState("");
  const [mapId, setMapId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [noticeIsCaution, setNoticeIsCaution] = useState(false); // saved, but with a note
  const [error, setError] = useState<string | null>(null);

  const apply = (next: RestaurantInfoView | null | undefined) => {
    if (!next) return;
    setView(next);
    setName(next.display_name ?? "");
    setBranches(next.branches?.length ? next.branches.map((b) => ({ name: b.name, address: b.address })) : [blank()]);
    setHotline(next.hotline ?? "");
    setInvite(next.invite ?? "");
    setMapId(next.map_upload_id ?? null);
  };

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const next = await getRestaurantInfo();
        if (alive) apply(next);
      } catch {
        if (alive) setError("Chưa tải được thông tin nhà hàng.");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const filled = branches.filter((b) => b.name.trim() || b.address.trim());
  const hotlineOk = !hotline.trim() || HOTLINE.test(hotline.trim());
  const canSave =
    !busy && name.trim().length > 0 && filled.length > 0 && filled.every((b) => b.name.trim() && b.address.trim()) && hotlineOk;
  const shownCount = view?.max_card_branches ?? 2;
  const savedMap = view?.map_url && mapId !== null && mapId === view.map_upload_id ? view.map_url : null;

  const setBranch = (index: number, patch: Partial<BranchDraft>) =>
    setBranches((prev) => prev.map((b, i) => (i === index ? { ...b, ...patch } : b)));

  const save = async () => {
    if (!canSave) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const next = await saveRestaurantInfo({
        display_name: name.trim(),
        branches: filled.map((b) => ({ name: b.name.trim(), address: b.address.trim() })),
        hotline: hotline.trim() || null,
        invite: invite.trim() || null,
        map_upload_id: mapId,
      });
      apply(next);
      const note = next.note ? RESTAURANT_SAVE_NOTE[next.note] : undefined;
      setNotice(note ?? RESTAURANT_SAVED_TEXT);
      setNoticeIsCaution(note !== undefined);
    } catch (err) {
      setError(friendlyError(err, "Chưa lưu được thông tin nhà hàng. Thử lại.").text);
    } finally {
      setBusy(false);
    }
  };

  const pickMap = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    setNotice(null);
    if (!RESTAURANT_MAP_TYPES.includes(file.type)) {
      setError(RESTAURANT_MAP_TYPE_TEXT);
      return;
    }
    if (file.size > RESTAURANT_MAP_MAX_BYTES) {
      setError(RESTAURANT_MAP_TOO_BIG_TEXT);
      return;
    }
    setBusy(true);
    try {
      const uploaded = await uploadRestaurantMap(file);
      setMapId(uploaded.upload_id);
      setNotice(RESTAURANT_MAP_READY_TEXT);
      setNoticeIsCaution(false);
    } catch (err) {
      setError(friendlyError(err, "Chưa tải được ảnh bản đồ. Thử lại.").text);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section id="restaurant" aria-label="Thông tin nhà hàng" className="p-6 rounded-2xl border border-slate-800 space-y-4">
      <h2 className="text-lg font-bold text-white flex items-center gap-2">
        <MapPin className="w-5 h-5 text-orange-400" />
        Thông tin nhà hàng
      </h2>
      <p className="text-sm text-slate-400">{RESTAURANT_CARD_NOTE}</p>
      {loading ? (
        <p className="text-sm text-slate-400">Đang tải…</p>
      ) : (
        <div className="grid grid-cols-[1fr_12rem] gap-6">
          <div className="space-y-3">
            {!view?.saved && <p className="text-sm text-amber-300">{RESTAURANT_EMPTY_TEXT}</p>}
            <label className="block text-sm text-slate-300">
              Tên hiển thị
              <input value={name} maxLength={60} onChange={(e) => setName(e.target.value)} className={FIELD} />
            </label>
            <fieldset className="space-y-2">
              <legend className="text-sm text-slate-300">Cơ sở</legend>
              {branches.map((branch, index) => (
                <div key={index} className="flex gap-2 items-center">
                  <input
                    aria-label={`Tên cơ sở ${index + 1}`}
                    value={branch.name}
                    maxLength={40}
                    placeholder="Cơ sở 1"
                    onChange={(e) => setBranch(index, { name: e.target.value })}
                    className={`${FIELD} max-w-[10rem]`}
                  />
                  <input
                    aria-label={`Địa chỉ cơ sở ${index + 1}`}
                    value={branch.address}
                    maxLength={160}
                    placeholder="Số nhà, phố, quận"
                    onChange={(e) => setBranch(index, { address: e.target.value })}
                    className={FIELD}
                  />
                  {branches.length > 1 && (
                    <button
                      type="button"
                      aria-label={`Bỏ cơ sở ${index + 1}`}
                      onClick={() => setBranches((prev) => prev.filter((_, i) => i !== index))}
                      className="p-2 rounded-lg text-slate-400 hover:text-white"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  )}
                </div>
              ))}
              {branches.length < MAX_BRANCHES && (
                <button
                  type="button"
                  onClick={() => setBranches((prev) => [...prev, blank()])}
                  className="inline-flex items-center gap-1 text-xs font-semibold text-orange-300"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Thêm cơ sở
                </button>
              )}
              <p className="text-xs text-slate-500">{RESTAURANT_BRANCHES_NOTE(shownCount)}</p>
            </fieldset>
            <label className="block text-sm text-slate-300">
              Hotline (không bắt buộc)
              <input value={hotline} maxLength={20} onChange={(e) => setHotline(e.target.value)} className={FIELD} />
            </label>
            {!hotlineOk && <p className="text-xs text-red-300">{RESTAURANT_HOTLINE_TEXT}</p>}
            <label className="block text-sm text-slate-300">
              Lời mời (không bắt buộc)
              <input value={invite} maxLength={120} onChange={(e) => setInvite(e.target.value)} className={FIELD} />
            </label>
            <p className="text-xs text-slate-500">{RESTAURANT_INVITE_NOTE}</p>
            <div className="block text-sm text-slate-300">
              <label htmlFor="restaurant-map-file">Ảnh bản đồ (PNG hoặc JPG, tối đa 5 MB, không bắt buộc)</label>
              <div className="mt-1">
                <FilePick id="restaurant-map-file" accept="image/png,image/jpeg" buttonLabel="Chọn ảnh bản đồ" onChange={(e) => void pickMap(e.target.files?.[0])} />
              </div>
            </div>
            {mapId && (
              <button type="button" onClick={() => setMapId(null)} className="text-xs text-slate-400 underline">
                Bỏ ảnh bản đồ
              </button>
            )}
            {error && (
              <p role="alert" className="text-sm text-red-300">
                {error}
              </p>
            )}
            {notice && (
              <p role="status" className={`text-sm ${noticeIsCaution ? "text-amber-300" : "text-emerald-300"}`}>
                {notice}
              </p>
            )}
            <button
              type="button"
              disabled={!canSave}
              onClick={() => void save()}
              className="px-4 py-2 rounded-xl bg-orange-600 text-white text-sm font-semibold disabled:opacity-[0.48] disabled:text-slate-100"
            >
              Lưu
            </button>
          </div>
          <figure className="space-y-1">
            <div
              data-testid="end-card-preview"
              className="aspect-[9/16] rounded-xl bg-[#3B2A1F] p-3 flex flex-col items-center gap-2 text-center"
            >
              <p className="text-sm font-bold text-white">{name.trim() || "Tên nhà hàng"}</p>
              {filled.slice(0, shownCount).map((b, i) => (
                <p key={i} className="text-xs text-white">{`${b.name.trim()}: ${b.address.trim()}`}</p>
              ))}
              {hotline.trim() && <p className="text-xs text-white">{`Hotline: ${hotline.trim()}`}</p>}
              {savedMap && (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={getMediaUrl(savedMap)} alt="Bản đồ" className="w-full rounded" />
              )}
              <p className="text-xs text-amber-300">{invite.trim() || "(câu kết của kịch bản)"}</p>
            </div>
            <figcaption className="text-xs text-slate-500">Xem trước (gần đúng)</figcaption>
          </figure>
        </div>
      )}
    </section>
  );
}
