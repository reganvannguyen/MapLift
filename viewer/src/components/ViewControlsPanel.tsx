import type { CameraViewMode } from "../scene";

interface ViewControlsPanelProps {
  viewMode: CameraViewMode;
  wallOpacity: number;
  walkViewActive: boolean;
  onChangeViewMode: (mode: CameraViewMode) => void;
  onWallOpacityChange: (value: number) => void;
  onResetCamera: () => void;
}

export function ViewControlsPanel({
  viewMode,
  wallOpacity,
  walkViewActive,
  onChangeViewMode,
  onWallOpacityChange,
  onResetCamera,
}: ViewControlsPanelProps) {
  return (
    <aside
      aria-label="Map view controls"
      className="pointer-events-auto absolute top-4 right-4 z-10 w-[216px] rounded-xl border border-slate-300/80 bg-white/85 px-3 py-2.5 shadow-sm backdrop-blur-md"
    >
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => onChangeViewMode("angled")}
          className={`rounded-lg px-2 py-1 text-[10.5px] font-medium transition ${
            viewMode === "angled" && !walkViewActive
              ? "bg-slate-900 text-white shadow-xs"
              : "border border-slate-300/80 bg-white/80 text-slate-700 hover:bg-slate-100"
          }`}
        >
          Angled
        </button>
        <button
          type="button"
          onClick={() => onChangeViewMode("top")}
          className={`rounded-lg px-2 py-1 text-[10.5px] font-medium transition ${
            viewMode === "top" && !walkViewActive
              ? "bg-slate-900 text-white shadow-xs"
              : "border border-slate-300/80 bg-white/80 text-slate-700 hover:bg-slate-100"
          }`}
        >
          Top-Down
        </button>
        <button
          type="button"
          onClick={onResetCamera}
          className="ml-auto rounded-lg border border-slate-300/80 bg-white/80 px-2 py-1 text-[10.5px] font-medium text-slate-700 transition hover:bg-slate-100"
        >
          Reset
        </button>
      </div>

      <label className="mt-2 flex items-center gap-2 text-[10px] font-medium text-slate-600">
        <span className="shrink-0">Opacity</span>
        <input
          type="range"
          min={0.2}
          max={1}
          step={0.02}
          value={wallOpacity}
          onChange={(e) => onWallOpacityChange(Number(e.target.value))}
          aria-label="Wall opacity"
          className="h-1.5 min-w-0 flex-1 accent-slate-800"
        />
        <span className="w-7 shrink-0 text-right font-mono text-[10px] text-slate-700">
          {Math.round(wallOpacity * 100)}%
        </span>
      </label>
    </aside>
  );
}
