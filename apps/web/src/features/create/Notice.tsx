import React from "react";
import Link from "next/link";
import { MENU_SETTINGS_HREF, type FriendlyMessage } from "@/lib/labels";

export default function Notice({ message }: { message: FriendlyMessage }) {
  return (
    <div role="alert" className="p-3 rounded-xl bg-red-500/10 border border-red-500/30 text-red-200 text-sm space-y-1">
      <p>{message.text}</p>
      {message.menuLink && (
        <Link href={MENU_SETTINGS_HREF} className="inline-block font-semibold text-orange-300 underline">
          {"Mở Cài đặt · Menu món"}
        </Link>
      )}
    </div>
  );
}
