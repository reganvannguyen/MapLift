import type { DirectionStep, RouteResult, ShortcutKind } from "../routing";
import type { CameraViewMode, MapFeatureInfo } from "../scene";
import type { VenueBundle } from "../types";
import {
  NavigationPanel,
  type NavPanelMode,
  type ShortcutButtonDef,
} from "./NavigationPanel";
import { ViewControlsPanel } from "./ViewControlsPanel";

interface ViewerStatusOverlayProps {
  bundle: VenueBundle | null;
  catalog: Map<string, MapFeatureInfo>;
  status: "loading" | "ready" | "error";
  error: string | null;
  viewMode: CameraViewMode;
  wallOpacity: number;
  embed: boolean;
  panelMode: NavPanelMode;
  selectedFeature: MapFeatureInfo | null;
  startId: string | null;
  destinationId: string | null;
  activeField: "start" | "end" | null;
  autoFocusField: "start" | "end" | null;
  routeResult: RouteResult | null;
  directionSteps: DirectionStep[];
  activeStepIndex: number | null;
  placeShortcuts: ShortcutButtonDef[];
  directionsShortcuts: ShortcutButtonDef[];
  shortcutFeedback: string | null;
  walkViewActive: boolean;
  onChangeViewMode: (mode: CameraViewMode) => void;
  onWallOpacityChange: (value: number) => void;
  onResetCamera: () => void;
  onSearchPick: (id: string) => void;
  onEntranceQuickStart: (entranceId: string) => void;
  onBackFromPlace: () => void;
  onFocusPlace: () => void;
  onStartDirectionsFromPlace: () => void;
  onPlaceShortcut: (kind: ShortcutKind) => void;
  onBackFromDirections: () => void;
  onActiveFieldChange: (field: "start" | "end" | null) => void;
  onSelectStart: (id: string | null) => void;
  onSelectDestination: (id: string | null) => void;
  onSwap: () => void;
  onClearDirections: () => void;
  onFrameRoute: () => void;
  onToggleWalkView: () => void;
  onSelectDirectionStep: (step: DirectionStep) => void;
  onDirectionsShortcut: (kind: ShortcutKind) => void;
  onRouteNearestEntrance: (exteriorEnd: "start" | "end", entranceId: string) => void;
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
  catalog,
  status,
  error,
  viewMode,
  wallOpacity,
  embed,
  panelMode,
  selectedFeature,
  startId,
  destinationId,
  activeField,
  autoFocusField,
  routeResult,
  directionSteps,
  activeStepIndex,
  placeShortcuts,
  directionsShortcuts,
  shortcutFeedback,
  walkViewActive,
  onChangeViewMode,
  onWallOpacityChange,
  onResetCamera,
  onSearchPick,
  onEntranceQuickStart,
  onBackFromPlace,
  onFocusPlace,
  onStartDirectionsFromPlace,
  onPlaceShortcut,
  onBackFromDirections,
  onActiveFieldChange,
  onSelectStart,
  onSelectDestination,
  onSwap,
  onClearDirections,
  onFrameRoute,
  onToggleWalkView,
  onSelectDirectionStep,
  onDirectionsShortcut,
  onRouteNearestEntrance,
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

  return (
    <>
      <NavigationPanel
        bundle={bundle}
        catalog={catalog}
        panelMode={panelMode}
        selectedFeature={selectedFeature}
        startId={startId}
        destinationId={destinationId}
        activeField={activeField}
        autoFocusField={autoFocusField}
        routeResult={routeResult}
        directionSteps={directionSteps}
        activeStepIndex={activeStepIndex}
        placeShortcuts={placeShortcuts}
        directionsShortcuts={directionsShortcuts}
        shortcutFeedback={shortcutFeedback}
        walkViewActive={walkViewActive}
        onSearchPick={onSearchPick}
        onEntranceQuickStart={onEntranceQuickStart}
        onBackFromPlace={onBackFromPlace}
        onFocusPlace={onFocusPlace}
        onStartDirectionsFromPlace={onStartDirectionsFromPlace}
        onPlaceShortcut={onPlaceShortcut}
        onBackFromDirections={onBackFromDirections}
        onActiveFieldChange={onActiveFieldChange}
        onSelectStart={onSelectStart}
        onSelectDestination={onSelectDestination}
        onSwap={onSwap}
        onClearDirections={onClearDirections}
        onFrameRoute={onFrameRoute}
        onToggleWalkView={onToggleWalkView}
        onSelectDirectionStep={onSelectDirectionStep}
        onDirectionsShortcut={onDirectionsShortcut}
        onRouteNearestEntrance={onRouteNearestEntrance}
      />

      <ViewControlsPanel
        viewMode={viewMode}
        wallOpacity={wallOpacity}
        walkViewActive={walkViewActive}
        onChangeViewMode={onChangeViewMode}
        onWallOpacityChange={onWallOpacityChange}
        onResetCamera={onResetCamera}
      />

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

      {!walkViewActive && (
        <div className="pointer-events-none absolute right-4 bottom-4 z-10 hidden items-center rounded-xl border border-slate-300/75 bg-white/75 px-3 py-2 text-[10px] text-slate-600 shadow-sm backdrop-blur-md lg:flex">
          Drag to pan · Right-drag or Shift+drag to rotate · Scroll to zoom
        </div>
      )}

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
