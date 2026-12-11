import { RefreshCw } from "lucide-react";

export function Spinner({ label, pad = "p-16" }: { label: string; pad?: string }) {
  return (
    <div role="status" className={`${pad} text-center text-slate-400 space-y-3`}>
      <RefreshCw className="w-6 h-6 animate-spin text-orange-400 mx-auto" />
      <p className="text-sm">{label}</p>
    </div>
  );
}
