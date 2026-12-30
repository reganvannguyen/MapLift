import type { CameraViewMode, MapFeatureInfo } from "../scene";
import type { VenueBundle } from "../types";

interface ViewerStatusOverlayProps {
  bundle: VenueBundle | null;
  status: "loading" | "ready" | "error";
  error: string | null;
  viewMode: CameraViewMode;
  embed: boolean;
  startFeature: MapFeatureInfo | null;
  destinationFeature: MapFeatureInfo | null;
  onChangeViewMode: (mode: CameraViewMode) => void;
  onResetCamera: () => void;
  onFocusFeature: (id: string) => void;
  onClearStart: () => void;
  onClearDestination: () => void;
  onRetry: () => void;
}

const LEGEND_ITEMS = [
  { label: "Anchor", color: "#b6c8dc", border: "#1e2f42" },
  { label: "Inline", color: "#dbe4ee", border: "#33465c" },
  { label: "Kiosk", color: "#ead7b5", border: "#6e502a" },
  { label: "Entrance", color: "#0284c7", border: "#0369a1" },
  { label: "Amenity", color: "#d97706", border: "#b45309" },
];

export function ViewerStatusOverlay({
  bundle,
  status,
  error,
  viewMode,
  embed,
  startFeature,
  destinationFeature,
  onChangeViewMode,
  onResetCamera,
  onFocusFeature,
  onClearStart,
  onClearDestination,
  onRetry,
}: ViewerStatusOverlayProps) {
  if (status === "error") {
    return (
      <div className="pointer-events-auto absolute inset-0 z-20 flex items-center justify-center bg-[#f2f1ec]/80 p-4 backdrop-blur-sm">
        <div className="w-full max-w-md rounded-2xl border border-rose-200 bg-white/95 p-5 shadow-lg">
          <h2 className="text-sm font-semibold text-slate-900">Unable to load venue map</h2>
          <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{error}</p>
          <button
            type="button"
            onClick={onRetry}
            className="mt-4 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-medium text-white transition hover:bg-slate-700"
          >
            Try again
          </button>
        </div>
      </div>
    );
  }

  if (embed) {
    return null;
  }

  const entranceCount =
    bundle?.opening.features.filter((f) => f.properties.category === "entrance").length ?? 0;
  const bounds = bundle?.manifest.bounds_m;
  const widthM = bounds ? Math.round(bounds[2] - bounds[0]) : 0;
  const depthM = bounds ? Math.round(bounds[3] - bounds[1]) : 0;
  const primaryLevel = bundle?.manifest.levels[0];

  return (
    <>
      <header className="pointer-events-auto absolute top-4 left-4 z-10 w-[280px] rounded-xl border border-slate-300/80 bg-white/82 px-4 py-3 shadow-sm backdrop-blur-md">
        <div className="flex items-start justify-between gap-2">
          <div>
            <p className="text-[10px] font-semibold tracking-[0.12em] text-slate-500 uppercase">
              MapLift 3D
            </p>
            <h1 className="text-sm font-semibold tracking-tight text-slate-900">
              {bundle ? bundle.manifest.name : "Loading venue…"}
            </h1>
          </div>
          {primaryLevel && (
            <span className="shrink-0 rounded-md border border-slate-300/80 bg-slate-100/90 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
              {primaryLevel.short_name}
            </span>
          )}
        </div>

        {bundle && (
          <p className="mt-1 text-[11px] text-slate-600">
            {bundle.unit.features.length} units · {entranceCount} entrances ·{" "}
            {bundle.amenity.features.length} amenities · {widthM}×{depthM} m
          </p>
        )}

        <div className="mt-3 flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => onChangeViewMode("angled")}
            className={`rounded-lg px-2.5 py-1 text-[11px] font-medium transition ${
              viewMode === "angled"
                ? "bg-slate-900 text-white shadow-xs"
                : "border border-slate-300/80 bg-white/80 text-slate-700 hover:bg-slate-100"
            }`}
          >
            Angled
          </button>
          <button
            type="button"
            onClick={() => onChangeViewMode("top")}
            className={`rounded-lg px-2.5 py-1 text-[11px] font-medium transition ${
              viewMode === "top"
                ? "bg-slate-900 text-white shadow-xs"
                : "border border-slate-300/80 bg-white/80 text-slate-700 hover:bg-slate-100"
            }`}
          >
            Top-Down
          </button>
          <button
            type="button"
            onClick={onResetCamera}
            className="ml-auto rounded-lg border border-slate-300/80 bg-white/80 px-2.5 py-1 text-[11px] font-medium text-slate-700 transition hover:bg-slate-100"
          >
            Reset
          </button>
        </div>

        {(startFeature || destinationFeature) && (
          <div className="mt-2.5 space-y-1 border-t border-slate-200/90 pt-2">
            {startFeature && (
              <div className="flex items-center justify-between gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50/90 px-2 py-1 text-[10px]">
                <button
                  type="button"
                  onClick={() => onFocusFeature(startFeature.id)}
                  className="min-w-0 truncate text-left font-medium text-emerald-900 hover:underline"
                >
                  <span className="font-semibold text-emerald-700">Start:</span>{" "}
                  {startFeature.name}
                </button>
                <button
                  type="button"
                  onClick={onClearStart}
                  aria-label="Clear start"
                  className="shrink-0 text-emerald-700 hover:text-emerald-950"
                >
                  ×
                </button>
              </div>
            )}
            {destinationFeature && (
              <div className="flex items-center justify-between gap-1.5 rounded-lg border border-rose-200 bg-rose-50/90 px-2 py-1 text-[10px]">
                <button
                  type="button"
                  onClick={() => onFocusFeature(destinationFeature.id)}
                  className="min-w-0 truncate text-left font-medium text-rose-900 hover:underline"
                >
                  <span className="font-semibold text-rose-700">End:</span>{" "}
                  {destinationFeature.name}
                </button>
                <button
                  type="button"
                  onClick={onClearDestination}
                  aria-label="Clear destination"
                  className="shrink-0 text-rose-700 hover:text-rose-950"
                >
                  ×
                </button>
              </div>
            )}
          </div>
        )}

        <p className="mt-2.5 text-[10px] leading-snug text-slate-500">
          Click a store to focus · Drag to orbit · Scroll/pinch to zoom
        </p>
      </header>

      <div className="pointer-events-none absolute bottom-4 left-4 z-10 hidden flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl border border-slate-300/75 bg-white/75 px-3 py-2 shadow-sm backdrop-blur-md sm:flex">
        {LEGEND_ITEMS.map((item) => (
          <span key={item.label} className="flex items-center gap-1.5 text-[10px] text-slate-700">
            <span
              className="inline-block h-2.5 w-2.5 rounded-xs border"
              style={{ backgroundColor: item.color, borderColor: item.border }}
            />
            {item.label}
          </span>
        ))}
      </div>

      {status === "loading" && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
          <div className="rounded-xl border border-slate-300/80 bg-white/85 px-4 py-2.5 text-xs font-medium text-slate-700 shadow-sm backdrop-blur-md">
            Loading 3D floorplan…
          </div>
        </div>
      )}
    </>
  );
}
