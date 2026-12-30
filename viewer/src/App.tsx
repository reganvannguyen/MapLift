import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { SelectionCard, ViewerStatusOverlay, WalkViewBar } from "./components";
import { useVenueBundle, useViewerParams } from "./hooks";
import { buildRoutingIndex, computeRoute } from "./routing";
import {
  ArchitecturalScene,
  buildFeatureCatalog,
  computeVenueTransform,
  CORRIDOR_SLAB_HEIGHT,
  geoPointToWorld,
  type CameraGoalRequest,
  type CameraViewMode,
} from "./scene";

const DEFAULT_BOUNDS: [number, number, number, number] = [0, 0, 445, 375];

export function App() {
  const { venue, from, to, embed } = useViewerParams();
  const { status, bundle, error, reload } = useVenueBundle(venue);

  const [viewMode, setViewMode] = useState<CameraViewMode>("angled");
  const [wallOpacity, setWallOpacity] = useState(0.88);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [startId, setStartId] = useState<string | null>(null);
  const [destinationId, setDestinationId] = useState<string | null>(null);
  const [activeField, setActiveField] = useState<"start" | "end" | null>(null);
  const [walkViewActive, setWalkViewActive] = useState(false);
  const [walkPlaying, setWalkPlaying] = useState(false);
  const [walkProgress, setWalkProgress] = useState(0);
  const [cameraRequest, setCameraRequest] = useState<CameraGoalRequest>({
    kind: "preset",
    mode: "angled",
    nonce: 0,
  });

  const nonceRef = useRef(0);
  const walkProgressRef = useRef(0);
  const appliedUrlIdsRef = useRef<string | null>(null);
  const lastFramedRouteKeyRef = useRef<string>("");

  const transform = useMemo(
    () => computeVenueTransform(bundle?.manifest.bounds_m ?? DEFAULT_BOUNDS),
    [bundle?.manifest.bounds_m],
  );
  const catalog = useMemo(
    () => (bundle ? buildFeatureCatalog(bundle, transform) : new Map()),
    [bundle, transform],
  );
  const routingIndex = useMemo(
    () => (bundle ? buildRoutingIndex(bundle) : null),
    [bundle],
  );

  // Apply ?from= and ?to= deep-link defaults once per loaded venue bundle.
  useEffect(() => {
    if (!bundle) return;
    if (appliedUrlIdsRef.current === bundle.manifest.venue_id) return;
    appliedUrlIdsRef.current = bundle.manifest.venue_id;
    if (from && catalog.has(from)) {
      setStartId(from);
    }
    if (to && catalog.has(to)) {
      setDestinationId(to);
    }
  }, [bundle, catalog, from, to]);

  const routeResult = useMemo(() => {
    if (!bundle || !routingIndex || !startId || !destinationId) {
      return null;
    }
    return computeRoute(bundle, routingIndex, startId, destinationId);
  }, [bundle, routingIndex, startId, destinationId]);

  const activeRouteElevationM = bundle?.manifest.levels[0]?.elevation_m ?? 0;

  const activeRoutePointsWorld = useMemo<[number, number, number][] | null>(() => {
    if (!routeResult || routeResult.status !== "ok") return null;
    const y = activeRouteElevationM + CORRIDOR_SLAB_HEIGHT + 0.72;
    return routeResult.pointsM.map(([x, ym]) => geoPointToWorld(x, ym, y, transform));
  }, [activeRouteElevationM, routeResult, transform]);

  const requestPreset = useCallback((mode: CameraViewMode) => {
    setWalkViewActive(false);
    setWalkPlaying(false);
    nonceRef.current += 1;
    setViewMode(mode);
    setCameraRequest({ kind: "preset", mode, nonce: nonceRef.current });
  }, []);

  const frameRoute = useCallback((ptsWorld: [number, number, number][]) => {
    setWalkViewActive(false);
    setWalkPlaying(false);
    setViewMode("angled");
    nonceRef.current += 1;
    setCameraRequest({ kind: "route", pointsWorld: ptsWorld, nonce: nonceRef.current });
  }, []);

  // Auto-frame the full route when a new valid route is computed.
  useEffect(() => {
    if (!routeResult || routeResult.status !== "ok" || !activeRoutePointsWorld) {
      lastFramedRouteKeyRef.current = "";
      setWalkViewActive(false);
      setWalkPlaying(false);
      return;
    }
    const routeKey = `${routeResult.startFeatureId}->${routeResult.endFeatureId}`;
    if (routeKey !== lastFramedRouteKeyRef.current) {
      lastFramedRouteKeyRef.current = routeKey;
      walkProgressRef.current = 0;
      setWalkProgress(0);
      frameRoute(activeRoutePointsWorld);
    }
  }, [activeRoutePointsWorld, frameRoute, routeResult]);

  const focusFeature = useCallback(
    (id: string) => {
      const info = catalog.get(id);
      if (!info) return;
      setWalkViewActive(false);
      setWalkPlaying(false);
      setSelectedId(id);
      nonceRef.current += 1;
      setCameraRequest({
        kind: "focus",
        worldPos: info.worldPos,
        spanM: info.spanM,
        topHeightM: info.topHeightM,
        facingDirsWorld: info.facingDirsWorld,
        nonce: nonceRef.current,
      });
    },
    [catalog],
  );

  // Hybrid map tap: fill focused Start/End input directly, otherwise open info card & fly in.
  const handleSelect = useCallback(
    (id: string) => {
      if (activeField === "start") {
        setStartId(id);
        setActiveField(null);
        return;
      }
      if (activeField === "end") {
        setDestinationId(id);
        setActiveField(null);
        return;
      }
      focusFeature(id);
    },
    [activeField, focusFeature],
  );

  const handleDirectionsFromCard = useCallback(() => {
    if (!selectedId) return;
    setDestinationId(selectedId);
    setSelectedId(null);
    if (!startId) {
      setActiveField("start");
    }
  }, [selectedId, startId]);

  const handleSwap = useCallback(() => {
    setStartId(destinationId);
    setDestinationId(startId);
  }, [destinationId, startId]);

  const handleClearAll = useCallback(() => {
    setStartId(null);
    setDestinationId(null);
    setWalkViewActive(false);
    setWalkPlaying(false);
    setWalkProgress(0);
    walkProgressRef.current = 0;
  }, []);

  const handleToggleWalkView = useCallback(() => {
    if (!routeResult || routeResult.status !== "ok") return;
    if (walkViewActive) {
      setWalkViewActive(false);
      setWalkPlaying(false);
      if (activeRoutePointsWorld) {
        frameRoute(activeRoutePointsWorld);
      }
    } else {
      setSelectedId(null);
      if (walkProgressRef.current >= 0.99) {
        walkProgressRef.current = 0;
        setWalkProgress(0);
      }
      setWalkViewActive(true);
      setWalkPlaying(true);
    }
  }, [activeRoutePointsWorld, frameRoute, routeResult, walkViewActive]);

  const handleJumpWaypoint = useCallback(
    (dir: -1 | 1) => {
      if (!routeResult || routeResult.status !== "ok" || routeResult.totalDistanceM <= 0) return;
      const total = routeResult.totalDistanceM;
      const curDist = walkProgressRef.current * total;
      const wps = routeResult.waypoints;
      let targetDist = curDist;
      if (dir === 1) {
        const next = wps.find((w) => w.distanceFromStartM > curDist + 1.5);
        targetDist = next ? next.distanceFromStartM : total;
      } else {
        const prevs = wps.filter((w) => w.distanceFromStartM < curDist - 1.5);
        targetDist = prevs.length > 0 ? prevs[prevs.length - 1].distanceFromStartM : 0;
      }
      const nextP = Math.max(0, Math.min(1, targetDist / total));
      walkProgressRef.current = nextP;
      setWalkProgress(nextP);
      setWalkPlaying(false);
    },
    [routeResult],
  );

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setSelectedId(null);
        setActiveField(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const selectedFeature = selectedId ? (catalog.get(selectedId) ?? null) : null;

  return (
    <main className="relative h-full w-full select-none overflow-hidden bg-[#f2f1ec]">
      <ArchitecturalScene
        bundle={bundle}
        transform={transform}
        catalog={catalog}
        wallOpacity={wallOpacity}
        hoveredId={hoveredId}
        selectedId={selectedId}
        startId={startId}
        destinationId={destinationId}
        activeRoutePointsM={routeResult?.status === "ok" ? routeResult.pointsM : null}
        activeRoutePointsWorld={activeRoutePointsWorld}
        activeRouteElevationM={activeRouteElevationM}
        walkViewActive={walkViewActive}
        walkPlaying={walkPlaying}
        walkProgress={walkProgress}
        walkProgressRef={walkProgressRef}
        cameraRequest={cameraRequest}
        onHoverChange={setHoveredId}
        onSelect={handleSelect}
        onClearSelection={() => setSelectedId(null)}
        onWalkProgressChange={setWalkProgress}
        onWalkFinish={() => setWalkPlaying(false)}
        onExitWalkView={() => {
          setWalkViewActive(false);
          setWalkPlaying(false);
        }}
      />
      <ViewerStatusOverlay
        bundle={bundle}
        catalog={catalog}
        status={status}
        error={error}
        viewMode={viewMode}
        wallOpacity={wallOpacity}
        embed={embed}
        startId={startId}
        destinationId={destinationId}
        activeField={activeField}
        routeResult={routeResult}
        walkViewActive={walkViewActive}
        onChangeViewMode={requestPreset}
        onWallOpacityChange={setWallOpacity}
        onResetCamera={() => requestPreset("angled")}
        onActiveFieldChange={setActiveField}
        onSelectStart={setStartId}
        onSelectDestination={setDestinationId}
        onSwap={handleSwap}
        onClearAll={handleClearAll}
        onFrameRoute={() => activeRoutePointsWorld && frameRoute(activeRoutePointsWorld)}
        onToggleWalkView={handleToggleWalkView}
        onRouteNearestEntrance={(exteriorEnd, entId) => {
          if (exteriorEnd === "start") {
            setStartId(entId);
          } else {
            setDestinationId(entId);
          }
        }}
        onRetry={reload}
      />
      {selectedFeature && status === "ready" && !walkViewActive && (
        <SelectionCard
          feature={selectedFeature}
          isStart={selectedFeature.id === startId}
          isDestination={selectedFeature.id === destinationId}
          onDirections={handleDirectionsFromCard}
          onFocus={() => focusFeature(selectedFeature.id)}
          onToggleStart={() =>
            setStartId((prev) => (prev === selectedFeature.id ? null : selectedFeature.id))
          }
          onToggleDestination={() =>
            setDestinationId((prev) => (prev === selectedFeature.id ? null : selectedFeature.id))
          }
          onClose={() => setSelectedId(null)}
        />
      )}
      {walkViewActive && routeResult?.status === "ok" && (
        <WalkViewBar
          playing={walkPlaying}
          progress={walkProgress}
          totalDistanceM={routeResult.totalDistanceM}
          onTogglePlay={() => setWalkPlaying((prev) => !prev)}
          onPrevWaypoint={() => handleJumpWaypoint(-1)}
          onNextWaypoint={() => handleJumpWaypoint(1)}
          onScrub={(p) => {
            walkProgressRef.current = p;
            setWalkProgress(p);
            setWalkPlaying(false);
          }}
          onExit={handleToggleWalkView}
        />
      )}
    </main>
  );
}

export default App;
