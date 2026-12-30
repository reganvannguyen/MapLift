import { formatCategoryLabel, type MapFeatureInfo } from "../scene";

interface SelectionCardProps {
  feature: MapFeatureInfo;
  isStart: boolean;
  isDestination: boolean;
  onDirections: () => void;
  onFocus: () => void;
  onToggleStart: () => void;
  onToggleDestination: () => void;
  onClose: () => void;
}

export function SelectionCard({
  feature,
  isStart,
  isDestination,
  onDirections,
  onFocus,
  onToggleStart,
  onToggleDestination,
  onClose,
}: SelectionCardProps) {
  return (
    <aside
      aria-label="Selected location details"
      className="pointer-events-auto absolute right-4 bottom-4 left-4 z-20 mx-auto max-w-sm rounded-2xl border border-slate-300/85 bg-white/90 p-4 shadow-lg backdrop-blur-md sm:left-auto sm:mx-0 sm:w-[300px]"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="rounded-md border border-slate-300/80 bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
              {formatCategoryLabel(feature.category)}
            </span>
            <span className="rounded-md border border-slate-300/80 bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
              {feature.shortLevelName}
            </span>
            {feature.kind === "unit" && !feature.hasIndoorOpening && (
              <span className="rounded-md border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                Exterior access
              </span>
            )}
          </div>
          <h2 className="mt-1.5 truncate text-sm font-semibold tracking-tight text-slate-900">
            {feature.name}
          </h2>
          {feature.kind === "unit" && feature.areaM2 > 0 && (
            <p className="mt-0.5 text-[11px] text-slate-500">
              Approx. {Math.round(feature.areaM2).toLocaleString()} m²
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close details"
          className="shrink-0 rounded-lg border border-transparent px-1.5 py-0.5 text-sm leading-none text-slate-500 transition hover:border-slate-200 hover:bg-slate-100 hover:text-slate-800"
        >
          ×
        </button>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={onDirections}
          className="rounded-lg bg-blue-600 px-2.5 py-1.5 text-[11px] font-semibold text-white shadow-xs transition hover:bg-blue-700"
        >
          Directions
        </button>
        <button
          type="button"
          onClick={onToggleStart}
          className={`flex-1 rounded-lg px-2 py-1.5 text-[11px] font-medium transition ${
            isStart
              ? "bg-emerald-600 text-white shadow-xs hover:bg-emerald-700"
              : "border border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100"
          }`}
        >
          {isStart ? "Start ✓" : "Start"}
        </button>
        <button
          type="button"
          onClick={onToggleDestination}
          className={`flex-1 rounded-lg px-2 py-1.5 text-[11px] font-medium transition ${
            isDestination
              ? "bg-rose-600 text-white shadow-xs hover:bg-rose-700"
              : "border border-rose-300 bg-rose-50 text-rose-800 hover:bg-rose-100"
          }`}
        >
          {isDestination ? "End ✓" : "End"}
        </button>
        <button
          type="button"
          onClick={onFocus}
          className="rounded-lg border border-slate-300/90 bg-white px-2 py-1.5 text-[11px] font-medium text-slate-700 transition hover:bg-slate-100"
        >
          Focus
        </button>
      </div>
    </aside>
  );
}
