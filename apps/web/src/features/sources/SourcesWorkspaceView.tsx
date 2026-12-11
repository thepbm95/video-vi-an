"use client";

import React from "react";
import { useUrlQuery } from "@/lib/useUrlQuery";
import ProcessingProgress from "./ProcessingProgress";
import SourcesListView from "./SourcesListView";
import SceneSearchView from "./SceneSearchView";
import DishLabelsView from "./DishLabelsView";

export default function SourcesWorkspaceView() {
  const { params, setQuery } = useUrlQuery();
  const tabParam = params.get("tab");
  const tab = tabParam === "search" ? "search" : tabParam === "dishes" ? "dishes" : "clips";
  const tabClass = (active: boolean) =>
    `px-4 py-2 rounded-xl text-sm font-semibold border ${
      active ? "bg-orange-600 border-orange-500 text-white" : "bg-slate-800 border-slate-700 text-slate-200"
    }`;

  return (
    <div className="space-y-6 max-w-6xl mx-auto">
      <h1 className="text-2xl font-black text-white tracking-tight">Kho clip</h1>
      <div role="tablist" aria-label="Kho clip" className="flex gap-2">
        <button type="button" role="tab" aria-selected={tab === "clips"} onClick={() => setQuery({}, "replace")} className={tabClass(tab === "clips")}>
          Clip
        </button>
        <button type="button" role="tab" aria-selected={tab === "search"} onClick={() => setQuery({ tab: "search" }, "replace")} className={tabClass(tab === "search")}>
          Tìm cảnh
        </button>
        <button type="button" role="tab" aria-selected={tab === "dishes"} onClick={() => setQuery({ tab: "dishes" }, "replace")} className={tabClass(tab === "dishes")}>
          Xác nhận món
        </button>
      </div>
      {tab === "clips" ? (
        <>
          <ProcessingProgress />
          <SourcesListView />
        </>
      ) : tab === "search" ? (
        <SceneSearchView />
      ) : (
        <DishLabelsView />
      )}
    </div>
  );
}
