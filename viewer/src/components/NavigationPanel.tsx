import { useMemo, useState } from "react";
import {
  formatWalkDuration,
  type DirectionStep,
  type RouteResult,
  type ShortcutKind,
} from "../routing";
import { formatCategoryLabel, type MapFeatureInfo } from "../scene";
import type { VenueBundle } from "../types";
import { DirectionsPanel } from "./DirectionsPanel";
import { SearchCombobox } from "./SearchCombobox";

export type NavPanelMode = "search" | "place" | "directions";

export interface ShortcutButtonDef {
  kind: ShortcutKind;
  label: string;
}

interface NavigationPanelProps {
  bundle: VenueBundle | null;
  catalog: Map<string, MapFeatureInfo>;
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
}

export function NavigationPanel({
  bundle,
  catalog,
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
}: NavigationPanelProps) {
  const [directionsOpen, setDirectionsOpen] = useState(true);

  const entrances = useMemo(
    () =>
      Array.from(catalog.values())
        .filter((f) => f.kind === "entrance")
        .slice(0, 5),
    [catalog],
  );

  const entranceCount =
    bundle?.opening.features.filter((f) => f.properties.category === "entrance").length ?? 0;
  const bounds = bundle?.manifest.bounds_m;
  const widthM = bounds ? Math.round(bounds[2] - bounds[0]) : 0;
  const depthM = bounds ? Math.round(bounds[3] - bounds[1]) : 0;
  const primaryLevel = bundle?.manifest.levels[0];
  const startFeature = startId ? (catalog.get(startId) ?? null) : null;

  return (
    <header className="pointer-events-auto absolute top-4 left-4 z-10 max-h-[calc(100vh-2rem)] w-[310px] overflow-y-auto rounded-xl border border-slate-300/80 bg-white/88 px-4 py-3 shadow-sm backdrop-blur-md">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[10px] font-semibold tracking-[0.12em] text-slate-500 uppercase">
            MapLift 3D
          </p>
          <h1 className="truncate text-sm font-semibold tracking-tight text-slate-900">
            {bundle ? bundle.manifest.name : "Loading venue…"}
          </h1>
        </div>
        {primaryLevel && (
          <span className="shrink-0 rounded-md border border-slate-300/80 bg-slate-100/90 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
            {primaryLevel.short_name}
          </span>
        )}
      </div>

      {bundle && panelMode === "search" && (
        <p className="mt-1 text-[11px] text-slate-600">
          {bundle.unit.features.length} units · {entranceCount} entrances ·{" "}
          {bundle.amenity.features.length} amenities · {widthM}×{depthM} m
        </p>
      )}

      {bundle && panelMode === "search" && (
        <div className="mt-2.5 space-y-2.5 border-t border-slate-200/90 pt-2.5">
          <SearchCombobox
            placeholder="Search stores, entrances, amenities…"
            valueId={null}
            catalog={catalog}
            onPick={onSearchPick}
          />

          {entrances.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-[10px] font-semibold tracking-wide text-slate-500 uppercase">
                Entrances
              </p>
              <div className="flex flex-wrap items-center gap-1">
                {entrances.map((ent, idx) => (
                  <button
                    key={ent.id}
                    type="button"
                    onClick={() => onEntranceQuickStart(ent.id)}
                    className="rounded-full border border-sky-200 bg-sky-50/90 px-2.5 py-0.5 text-[10.5px] font-medium text-sky-900 transition hover:bg-sky-100"
                  >
                    {ent.hasDisplayName ? ent.name : `Entrance ${idx + 1}`}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {bundle && panelMode === "place" && selectedFeature && (
        <div className="mt-2.5 space-y-2.5 border-t border-slate-200/90 pt-2.5">
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={onBackFromPlace}
              className="rounded-md px-1.5 py-0.5 text-[11px] font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900"
            >
              ← Back
            </button>
            <button
              type="button"
              onClick={onFocusPlace}
              className="rounded-md border border-slate-300/80 bg-white px-2 py-0.5 text-[10.5px] font-medium text-slate-700 transition hover:bg-slate-100"
            >
              Focus
            </button>
          </div>

          <div>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="rounded-md border border-slate-300/80 bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
                {formatCategoryLabel(selectedFeature.category)}
              </span>
              <span className="rounded-md border border-slate-300/80 bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                {selectedFeature.shortLevelName}
              </span>
              {selectedFeature.kind === "unit" && !selectedFeature.hasIndoorOpening && (
                <span className="rounded-md border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                  Exterior access
                </span>
              )}
            </div>
            <h2 className="mt-1.5 text-base font-semibold tracking-tight text-slate-900">
              {selectedFeature.name}
            </h2>
          </div>

          <div className="min-h-[48px] rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-2.5 py-2 text-[10px] text-slate-400">
            Store details coming soon
          </div>

          <button
            type="button"
            onClick={onStartDirectionsFromPlace}
            className="w-full rounded-lg bg-blue-600 px-3 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-blue-700"
          >
            Directions
          </button>

          {selectedFeature.hasIndoorOpening && placeShortcuts.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              {placeShortcuts.map((sc) => (
                <button
                  key={sc.kind}
                  type="button"
                  onClick={() => onPlaceShortcut(sc.kind)}
                  className="rounded-full border border-amber-200 bg-amber-50/90 px-2.5 py-0.5 text-[10px] font-medium text-amber-900 transition hover:bg-amber-100"
                >
                  {sc.label}
                </button>
              ))}
            </div>
          )}

          {shortcutFeedback && (
            <p className="text-[10px] text-amber-800">{shortcutFeedback}</p>
          )}
        </div>
      )}

      {bundle && panelMode === "directions" && (
        <div className="mt-2.5 space-y-2 border-t border-slate-200/90 pt-2.5">
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={onBackFromDirections}
              className="rounded-md px-1.5 py-0.5 text-[11px] font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900"
            >
              ← Back
            </button>
            <span className="text-[11px] font-semibold text-slate-800">Directions</span>
            <button
              type="button"
              onClick={onClearDirections}
              className="rounded-md px-1.5 py-0.5 text-[10.5px] font-medium text-slate-500 transition hover:bg-slate-100 hover:text-slate-800"
            >
              Clear
            </button>
          </div>

          <div className="flex items-center gap-1.5">
            <div className="min-w-0 flex-1 space-y-1.5">
              <SearchCombobox
                placeholder="Choose starting point…"
                valueId={startId}
                catalog={catalog}
                isActive={activeField === "start"}
                autoFocus={autoFocusField === "start"}
                accentClass="bg-emerald-500"
                onFocus={() => onActiveFieldChange("start")}
                onBlur={() => onActiveFieldChange(null)}
                onPick={(id) => onSelectStart(id)}
                onClear={() => onSelectStart(null)}
              />
              <SearchCombobox
                placeholder="Choose destination…"
                valueId={destinationId}
                catalog={catalog}
                isActive={activeField === "end"}
                autoFocus={autoFocusField === "end"}
                accentClass="bg-rose-500"
                onFocus={() => onActiveFieldChange("end")}
                onBlur={() => onActiveFieldChange(null)}
                onPick={(id) => onSelectDestination(id)}
                onClear={() => onSelectDestination(null)}
              />
            </div>
            <button
              type="button"
              onClick={onSwap}
              title="Swap departure and destination"
              className="shrink-0 rounded-lg border border-slate-300/80 bg-white/90 px-2 py-2.5 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
            >
              ⇅
            </button>
          </div>

          {!startId && entrances.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              {entrances.map((ent, idx) => (
                <button
                  key={ent.id}
                  type="button"
                  onClick={() => onSelectStart(ent.id)}
                  className="rounded-full border border-sky-200 bg-sky-50/90 px-2 py-0.5 text-[10px] font-medium text-sky-900 transition hover:bg-sky-100"
                >
                  {ent.hasDisplayName ? ent.name : `Entrance ${idx + 1}`}
                </button>
              ))}
            </div>
          )}

          {startId && startFeature?.hasIndoorOpening && directionsShortcuts.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              {directionsShortcuts.map((sc) => (
                <button
                  key={sc.kind}
                  type="button"
                  onClick={() => onDirectionsShortcut(sc.kind)}
                  className="rounded-full border border-amber-200 bg-amber-50/90 px-2 py-0.5 text-[10px] font-medium text-amber-900 transition hover:bg-amber-100"
                >
                  {sc.label}
                </button>
              ))}
            </div>
          )}

          {shortcutFeedback && (
            <p className="text-[10px] text-amber-800">{shortcutFeedback}</p>
          )}

          {activeField && (
            <p className="text-[10px] text-blue-700">
              Tip: tap any store or marker on the 3D map to set{" "}
              {activeField === "start" ? "Departure" : "Destination"}
            </p>
          )}

          {routeResult?.status === "ok" && (
            <div className="rounded-xl border border-blue-200 bg-blue-50/85 p-2.5">
              <div className="flex items-baseline justify-between gap-2">
                <div>
                  <span className="text-sm font-semibold text-slate-900">
                    {Math.round(routeResult.totalDistanceM)} m
                  </span>
                  <span className="ml-1.5 text-[11px] font-medium text-slate-600">
                    · {formatWalkDuration(routeResult.estimatedWalkSec)} walk
                  </span>
                </div>
                <span className="font-mono text-[9px] text-slate-500">
                  A* {routeResult.solveTimeMs.toFixed(2)} ms
                </span>
              </div>
              <div className="mt-2 flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={onToggleWalkView}
                  className={`flex-1 rounded-lg px-2.5 py-1.5 text-[11px] font-semibold transition ${
                    walkViewActive
                      ? "bg-slate-900 text-white"
                      : "bg-blue-600 text-white hover:bg-blue-700"
                  }`}
                >
                  {walkViewActive ? "Exit Walk View" : "Walk View"}
                </button>
                <button
                  type="button"
                  onClick={onFrameRoute}
                  className="rounded-lg border border-blue-300 bg-white px-2.5 py-1.5 text-[11px] font-medium text-blue-800 hover:bg-blue-100/60"
                >
                  Fit
                </button>
              </div>

              {directionSteps.length > 0 && (
                <div className="mt-2 border-t border-blue-200/80 pt-2">
                  <button
                    type="button"
                    onClick={() => setDirectionsOpen((prev) => !prev)}
                    className="flex w-full items-center justify-between text-[10.5px] font-semibold text-slate-800 hover:text-slate-950"
                  >
                    <span>Directions ({directionSteps.length} steps)</span>
                    <span aria-hidden="true">{directionsOpen ? "▾" : "▸"}</span>
                  </button>
                  {directionsOpen && (
                    <div className="mt-1.5">
                      <DirectionsPanel
                        steps={directionSteps}
                        activeStepIndex={activeStepIndex}
                        onSelectStep={onSelectDirectionStep}
                      />
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {routeResult?.status === "exterior_only" && (
            <div className="rounded-xl border border-amber-300 bg-amber-50/95 p-2.5 text-[10px] leading-snug text-amber-900">
              <p className="font-semibold">Exterior access only</p>
              <p className="mt-0.5 text-amber-800">{routeResult.message}</p>
              {routeResult.nearestEntranceId && (
                <button
                  type="button"
                  onClick={() =>
                    onRouteNearestEntrance(routeResult.whichEnd, routeResult.nearestEntranceId!)
                  }
                  className="mt-2 rounded-lg border border-amber-400 bg-white px-2.5 py-1 text-[10px] font-semibold text-amber-900 hover:bg-amber-100"
                >
                  Route to nearest entrance
                </button>
              )}
            </div>
          )}

          {routeResult?.status === "unreachable" && (
            <div className="rounded-xl border border-rose-200 bg-rose-50/90 p-2 text-[10px] text-rose-800">
              {routeResult.reason}
            </div>
          )}

          {routeResult?.status === "same_location" && (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-2 text-[10px] text-slate-600">
              Departure and Destination are the same location.
            </div>
          )}
        </div>
      )}
    </header>
  );
}
