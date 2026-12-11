"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { UtensilsCrossed, FileUp, CheckCircle2, Search } from "lucide-react";
import {
  getMenuItems,
  importMenuFile,
  type MenuItemOut,
} from "@/lib/api";
import { fold } from "@/lib/foldText";
import FilePick from "@/components/FilePick";

interface Props {
  /** Name of the signed-in reviewer, recorded by the server as the approver. */
  reviewerName?: string | null;
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

function isJsonFile(file: File): boolean {
  return file.name.toLowerCase().endsWith(".json") || file.type === "application/json";
}

/* Chữ cái đầu của tên món (đã bỏ dấu); tên không bắt đầu bằng A-Z vào nhóm "#". */
function letterOf(name: string): string {
  const ch = fold(name).trim().charAt(0).toUpperCase();
  return /[A-Z]/.test(ch) ? ch : "#";
}

function groupByLetter(list: MenuItemOut[]): [string, MenuItemOut[]][] {
  const groups = new Map<string, MenuItemOut[]>();
  for (const item of list) {
    const key = letterOf(item.canonical_name);
    const bucket = groups.get(key);
    if (bucket) bucket.push(item);
    else groups.set(key, [item]);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => (a === "#" ? 1 : b === "#" ? -1 : a.localeCompare(b)))
    .map(([letter, group]) => [
      letter,
      [...group].sort((x, y) => x.canonical_name.localeCompare(y.canonical_name, "vi")),
    ]);
}

export default function MenuSection({ reviewerName }: Props) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [items, setItems] = useState<MenuItemOut[]>([]);
  const [itemsLoaded, setItemsLoaded] = useState(false);
  const [itemsError, setItemsError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState(false);

  const [file, setFile] = useState<File | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const [importMessage, setImportMessage] = useState<string | null>(null);

  const loadItems = useCallback(async () => {
    try {
      const rows = await getMenuItems();
      setItems(rows ?? []);
      setItemsError(null);
    } catch (err) {
      setItemsError(errorText(err, "Không thể tải danh sách món"));
    } finally {
      setItemsLoaded(true);
    }
  }, []);

  useEffect(() => {
    loadItems();
  }, [loadItems]);

  const filtered = useMemo(() => {
    const q = fold(query.trim());
    if (!q) return items;
    return items.filter(
      (item) =>
        fold(item.canonical_name).includes(q) || item.aliases.some((a) => fold(a).includes(q))
    );
  }, [items, query]);

  // Đang tìm thì luôn hiện kết quả; không tìm thì danh sách thu gọn tới khi bấm mở.
  const searching = query.trim() !== "";
  const showList = expanded || searching;

  const requestImport = () => {
    setImportError(null);
    setImportMessage(null);
    if (!file) {
      setImportError("Hãy chọn tệp thực đơn do chủ quán đã duyệt.");
      return;
    }
    if (!isJsonFile(file)) {
      setImportError("Tệp này không phải tệp thực đơn. Hãy chọn tệp vian-menu chủ quán gửi.");
      return;
    }
    setConfirming(true);
  };

  const confirmImport = async () => {
    if (!file) return;
    setImporting(true);
    setImportError(null);
    try {
      const snapshot = await importMenuFile(file);
      setImportMessage(
        `Đã nhập và duyệt thực đơn (${snapshot.item_count} món). Từ giờ kịch bản chỉ dùng các món này.`
      );
      setConfirming(false);
      setFile(null);
      if (fileRef.current) fileRef.current.value = "";
      await loadItems();
    } catch (err) {
      setConfirming(false);
      setImportError(errorText(err, "Không thể nhập thực đơn"));
    } finally {
      setImporting(false);
    }
  };

  return (
    <section
      id="menu"
      aria-label="Menu món"
      className="p-6 rounded-2xl border border-slate-800 space-y-4"
    >
      <div className="flex items-center justify-between">
        <h2 className="text-base font-bold text-white flex items-center gap-2">
          <UtensilsCrossed className="w-5 h-5 text-orange-400" />
          <span>Menu món</span>
        </h2>
        {itemsLoaded && !itemsError && (
          <span className="text-xs text-slate-400">{items.length} món</span>
        )}
      </div>

      <div className="p-4 rounded-xl bg-slate-900 border border-slate-800 space-y-3">
        <h3 className="text-sm font-bold text-white flex items-center gap-2">
          <FileUp className="w-4 h-4 text-orange-400" />
          <span>Nhập thực đơn từ tệp của chủ quán</span>
        </h3>
        <p className="text-xs text-amber-300 leading-relaxed">
          Đây là nhập và duyệt trong một bước: thực đơn trong tệp thay thế thực đơn đã duyệt hiện tại
          ngay khi bạn xác nhận
          {reviewerName ? (
            <>
              , người duyệt được ghi là <strong>{reviewerName}</strong>
            </>
          ) : (
            ", người duyệt được ghi là tài khoản đang đăng nhập"
          )}
          . Chỉ nhập tệp mà chủ quán đã kiểm tra.
        </p>

        <div className="space-y-1">
          <label htmlFor="menu-file" className="block text-xs font-medium text-slate-400">
            Tệp thực đơn của chủ quán
          </label>
          <FilePick
            id="menu-file"
            inputRef={fileRef}
            accept=".json,application/json"
            buttonLabel="Chọn tệp"
            fileName={file?.name ?? null}
            onChange={(e) => {
              setFile(e.target.files?.[0] ?? null);
              setConfirming(false);
              setImportError(null);
            }}
          />
        </div>

        {importError && (
          <p role="alert" className="text-xs text-red-300">
            {importError}
          </p>
        )}
        {importMessage && (
          <p role="status" className="text-xs text-emerald-300 flex items-center gap-1.5">
            <CheckCircle2 className="w-4 h-4" />
            <span>{importMessage}</span>
          </p>
        )}

        {confirming ? (
          <div className="p-3 rounded-lg bg-amber-950/40 border border-amber-800/80 space-y-2">
            <p className="text-xs text-amber-200">
              Thực đơn trong tệp sẽ trở thành thực đơn đã duyệt ngay, không còn bước duyệt riêng.
              Tiếp tục?
            </p>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirming(false)}
                className="px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300 text-xs"
              >
                Hủy
              </button>
              <button
                type="button"
                disabled={importing}
                onClick={confirmImport}
                className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-[0.48] text-white text-xs font-bold"
              >
                Xác nhận nhập và duyệt
              </button>
            </div>
          </div>
        ) : (
          <div className="flex justify-end">
            <button
              type="button"
              onClick={requestImport}
              className="px-4 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 text-white text-xs font-bold"
            >
              Nhập và duyệt thực đơn
            </button>
          </div>
        )}
      </div>

      <div className="space-y-3">
        <div className="relative">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="search"
            aria-label="Tìm món"
            placeholder="Tìm món (không cần gõ dấu)..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="w-full pl-9 pr-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs focus:outline-none focus:border-orange-500"
          />
        </div>

        {itemsError && (
          <p role="alert" className="text-xs text-red-300">
            {itemsError}
          </p>
        )}

        {itemsLoaded && !itemsError && items.length === 0 && (
          <p className="text-xs text-slate-500">
            Chưa có thực đơn đã duyệt. Nhập tệp thực đơn ở trên để bắt đầu.
          </p>
        )}

        {items.length > 0 && filtered.length === 0 && (
          <p className="text-xs text-slate-500">Không có món nào khớp với từ khoá.</p>
        )}

        {items.length > 0 && !searching && (
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            className="text-xs font-semibold text-orange-400 hover:text-orange-300"
          >
            {expanded ? "Thu gọn danh sách" : "Mở danh sách món"}
          </button>
        )}

        {showList &&
          groupByLetter(filtered).map(([letter, group]) => (
            <div key={letter} className="space-y-2">
              <h4 className="text-xs font-bold text-orange-300">{letter}</h4>
              <ul className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                {group.map((item) => (
                  <li
                    key={item.id}
                    className="p-3 rounded-lg bg-slate-900 border border-slate-800 text-xs"
                  >
                    <span className="font-semibold text-white">{item.canonical_name}</span>
                    {item.aliases.length > 0 && (
                      <span className="block text-slate-500 mt-0.5">
                        Tên gọi khác: {item.aliases.join(", ")}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
      </div>
    </section>
  );
}
