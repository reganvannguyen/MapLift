import { useMemo, useState } from "react";
import { formatWalkDuration, type RouteResult } from "../routing";
import { formatCategoryLabel, type MapFeatureInfo } from "../scene";

interface RouteBarProps {
  catalog: Map<string, MapFeatureInfo>;
  startId: string | null;
  destinationId: string | null;
  activeField: "start" | "end" | null;
  routeResult: RouteResult | null;
  walkViewActive: boolean;
  onActiveFieldChange: (field: "start" | "end" | null) => void;
  onSelectStart: (id: string | null) => void;
  onSelectDestination: (id: string | null) => void;
  onSwap: () => void;
  onClearAll: () => void;
  onFrameRoute: () => void;
  onToggleWalkView: () => void;
  onRouteNearestEntrance: (exteriorEnd: "start" | "end", entranceId: string) => void;
}

function SearchCombobox({
  placeholder,
  valueId,
  catalog,
  isActive,
  accentClass,
  onFocus,
  onBlur,
  onPick,
  onClear,
}: {
  placeholder: string;
  valueId: string | null;
  catalog: Map<string, MapFeatureInfo>;
  isActive: boolean;
  accentClass: string;
  onFocus: () => void;
  onBlur: () => void;
  onPick: (id: string) => void;
  onClear: () => void;
}) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);

  const selected = valueId ? catalog.get(valueId) ?? null : null;
  const displayValue = open ? query : (selected?.name ?? "");

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    const all = Array.from(catalog.values());
    const filtered = q
      ? all.filter((item) => {
          if (item.name.toLowerCase().includes(q)) return true;
          if (item.category.toLowerCase().includes(q)) return true;
          return item.aliases.some((a) => a.toLowerCase().includes(q));
        })
      : all.filter((item) => item.hasDisplayName);

    filtered.sort((a, b) => {
      const aStarts = q && a.name.toLowerCase().startsWith(q) ? 0 : 1;
      const bStarts = q && b.name.toLowerCase().startsWith(q) ? 0 : 1;
      if (aStarts !== bStarts) return aStarts - bStarts;
      const tier = (f: MapFeatureInfo) =>
        f.kind === "entrance" ? 0 : f.category === "anchor" ? 1 : f.kind === "amenity" ? 2 : 3;
      const ta = tier(a);
      const tb = tier(b);
      if (ta !== tb) return ta - tb;
      return b.areaM2 - a.areaM2;
    });
    return filtered.slice(0, 7);
  }, [catalog, query]);

  return (
    <div className="relative">
      <div
        className={`flex items-center gap-1.5 rounded-lg border bg-white/95 px-2.5 py-1.5 transition ${
          isActive ? "border-blue-500 ring-2 ring-blue-200" : "border-slate-300/90"
        }`}
      >
        <span className={`h-2 w-2 shrink-0 rounded-full ${accentClass}`} />
        <input
          type="text"
          value={displayValue}
          placeholder={placeholder}
          onFocus={() => {
            setQuery(selected?.name ?? "");
            setOpen(true);
            onFocus();
          }}
          onBlur={() => {
            // Delay close so dropdown button clicks register cleanly.
            window.setTimeout(() => {
              setOpen(false);
              setQuery("");
              onBlur();
            }, 140);
          }}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
          className="w-full min-w-0 bg-transparent text-[11px] font-medium text-slate-900 placeholder:text-slate-400 focus:outline-none"
        />
        {valueId && (
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              setQuery("");
              onClear();
            }}
            aria-label={`Clear ${placeholder}`}
            className="shrink-0 text-xs text-slate-400 hover:text-slate-700"
          >
            ×
          </button>
        )}
      </div>

      {open && matches.length > 0 && (
        <ul className="absolute right-0 left-0 z-30 mt-1 max-h-52 overflow-y-auto rounded-xl border border-slate-200 bg-white py-1 shadow-lg">
          {matches.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => {
                  onPick(item.id);
                  setOpen(false);
                  setQuery("");
                }}
                className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-[11px] hover:bg-slate-100"
              >
                <span className="truncate font-medium text-slate-800">{item.name}</span>
                <span className="flex shrink-0 items-center gap-1">
                  {item.kind === "unit" && !item.hasIndoorOpening && (
                    <span className="rounded bg-amber-100 px-1 py-0.5 text-[9px] font-medium text-amber-800">
                      Ext
                    </span>
                  )}
                  <span className="text-[9px] text-slate-500">
                    {formatCategoryLabel(item.category)}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function RouteBar({
  catalog,
  startId,
  destinationId,
  activeField,
  routeResult,
  walkViewActive,
  onActiveFieldChange,
  onSelectStart,
  onSelectDestination,
  onSwap,
  onClearAll,
  onFrameRoute,
  onToggleWalkView,
  onRouteNearestEntrance,
}: RouteBarProps) {
  const entrances = useMemo(
    () =>
      Array.from(catalog.values())
        .filter((f) => f.kind === "entrance")
        .slice(0, 5),
    [catalog],
  );

  return (
    <div className="mt-2.5 space-y-2 border-t border-slate-200/90 pt-2.5">
      <div className="flex items-start gap-1.5">
        <div className="min-w-0 flex-1 space-y-1.5">
          <SearchCombobox
            placeholder="Start store or entrance…"
            valueId={startId}
            catalog={catalog}
            isActive={activeField === "start"}
            accentClass="bg-emerald-500"
            onFocus={() => onActiveFieldChange("start")}
            onBlur={() => onActiveFieldChange(null)}
            onPick={(id) => onSelectStart(id)}
            onClear={() => onSelectStart(null)}
          />
          <SearchCombobox
            placeholder="Destination store…"
            valueId={destinationId}
            catalog={catalog}
            isActive={activeField === "end"}
            accentClass="bg-rose-500"
            onFocus={() => onActiveFieldChange("end")}
            onBlur={() => onActiveFieldChange(null)}
            onPick={(id) => onSelectDestination(id)}
            onClear={() => onSelectDestination(null)}
          />
        </div>
        <div className="flex shrink-0 flex-col gap-1">
          <button
            type="button"
            onClick={onSwap}
            title="Swap start and destination"
            className="rounded-lg border border-slate-300/80 bg-white/90 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
          >
            ⇅
          </button>
          {(startId || destinationId) && (
            <button
              type="button"
              onClick={onClearAll}
              title="Clear route"
              className="rounded-lg border border-slate-300/80 bg-white/90 px-2 py-1 text-[10px] font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-800"
            >
              ×
            </button>
          )}
        </div>
      </div>

      {/* Quick Entrance chips when Start is empty */}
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

      {activeField && (
        <p className="text-[10px] text-blue-700">
          Tip: tap any store or marker on the 3D map to set{" "}
          {activeField === "start" ? "Start" : "Destination"}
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
          Start and Destination are the same location.
        </div>
      )}
    </div>
  );
}
