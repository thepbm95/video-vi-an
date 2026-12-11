"use client";

interface SegmentedOption<T extends string> {
  value: T;
  label: string;
}

interface SegmentedProps<T extends string> {
  ariaLabel: string;
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  /** true: các nút chia đều hết bề ngang (dùng cho tab trong cột). */
  fill?: boolean;
}

/** Nhóm nút chọn một trong vài mục (Đơn giản / Đầy đủ…). Nút đang chọn có aria-pressed=true. */
export default function Segmented<T extends string>({ ariaLabel, options, value, onChange, fill = false }: SegmentedProps<T>) {
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={`rounded-[10px] border border-ed-line bg-ed-bg p-[3px] ${fill ? "grid w-full" : "inline-flex flex-none"}`}
      style={fill ? { gridTemplateColumns: `repeat(${options.length}, minmax(0, 1fr))` } : undefined}
    >
      {options.map((option) => {
        const selected = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={selected}
            onClick={() => {
              if (!selected) onChange(option.value);
            }}
            className={`min-h-8 rounded-lg px-3 text-[13px] font-medium transition hover:brightness-125 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent ${
              selected ? "bg-ed-sel text-ed-text" : "bg-transparent text-ed-muted"
            }`}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
