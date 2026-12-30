import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ViewerStatusOverlay,
  WalkViewBar,
  type NavPanelMode,
  type ShortcutButtonDef,
} from "./components";
import { useVenueBundle, useViewerParams } from "./hooks";
import {
  buildRoutingIndex,
  computeRoute,
  findNearestShortcut,
  generateTurnByTurnSteps,
  getShortcutCandidateIds,
  type DirectionStep,
  type ShortcutKind,
} from "./routing";
import {
  ArchitecturalScene,
  buildFeatureCatalog,
  computeVenueTransform,
  CORRIDOR_SLAB_HEIGHT,
  geoPointToWorld,
  type CameraGoalRequest,
  type CameraViewMode,
  type MapFeatureInfo,
} from "./scene";
import type { VenueBundle } from "./types";

const DEFAULT_BOUNDS: [number, number, number, number] = [0, 0, 445, 375];

function computeShortcutsForOrigin(
  bundle: VenueBundle | null,
  catalog: Map<string, MapFeatureInfo>,
  originId: string | null,
): ShortcutButtonDef[] {
  if (!bundle || !originId) return [];
  const buttons: ShortcutButtonDef[] = [];
  const hasRestroom = getShortcutCandidateIds(bundle, "restroom").length > 0;
  const hasFoodCourt = getShortcutCandidateIds(bundle, "food_court").length > 0;
  const hasAmenity = getShortcutCandidateIds(bundle, "amenity").length > 0;
  const hasEntrance = getShortcutCandidateIds(bundle, "entrance").length > 0;

  if (hasRestroom) {
    buttons.push({ kind: "restroom", label: "Nearest Restroom" });
  }
  if (hasFoodCourt) {
    buttons.push({ kind: "food_court", label: "Food Court" });
  }
  if (!hasRestroom && !hasFoodCourt && hasAmenity) {
    buttons.push({ kind: "amenity", label: "Nearest Amenity" });
  }
  if (catalog.get(originId)?.kind !== "entrance" && hasEntrance) {
    buttons.push({ kind: "entrance", label: "Nearest Entrance" });
  }
  return buttons;
}

export function App() {
  const { venue, from, to, embed } = useViewerParams();
  const { status, bundle, error, reload } = useVenueBundle(venue);

  const [viewMode, setViewMode] = useState<CameraViewMode>("angled");
  const [wallOpacity, setWallOpacity] = useState(0.88);
  const [panelMode, setPanelMode] = useState<NavPanelMode>("search");
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [startId, setStartId] = useState<string | null>(null);
  const [destinationId, setDestinationId] = useState<string | null>(null);
  const [returnToPlaceId, setReturnToPlaceId] = useState<string | null>(null);
  const [activeField, setActiveField] = useState<"start" | "end" | null>(null);
  const [autoFocusField, setAutoFocusField] = useState<"start" | "end" | null>(null);
  const [activeStepIndex, setActiveStepIndex] = useState<number | null>(null);
  const [shortcutFeedback, setShortcutFeedback] = useState<string | null>(null);
  const [walkViewActive, setWalkViewActive] = useState(false);
  const [walkPlaying, setWalkPlaying] = useState(false);
  const [walkProgress, setWalkProgress] = useState(0);
  const [cameraRequest, setCameraRequest] = useState<CameraGoalRequest>({
    kind: "preset",
    mode: "angled",
    nonce: 0,
  });

  const nonceRef = useRef(0);
  const viewModeRef = useRef<CameraViewMode>(viewMode);
  const walkProgressRef = useRef(0);
  const appliedUrlIdsRef = useRef<string | null>(null);
  const lastFramedRouteKeyRef = useRef<string>("");

  useEffect(() => {
    viewModeRef.current = viewMode;
  }, [viewMode]);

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
    const validFrom = from && catalog.has(from) ? from : null;
    const validTo = to && catalog.has(to) ? to : null;
    if (validFrom && validTo) {
      setStartId(validFrom);
      setDestinationId(validTo);
      setPanelMode("directions");
    } else if (validTo) {
      setDestinationId(validTo);
      setPanelMode("directions");
      setActiveField("start");
      setAutoFocusField("start");
    } else if (validFrom) {
      setStartId(validFrom);
      setPanelMode("directions");
      setActiveField("end");
      setAutoFocusField("end");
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

  const directionSteps = useMemo<DirectionStep[]>(() => {
    if (!bundle || !routeResult || routeResult.status !== "ok") return [];
    const startName = catalog.get(routeResult.startFeatureId)?.name ?? "Start";
    const endName = catalog.get(routeResult.endFeatureId)?.name ?? "Destination";
    return generateTurnByTurnSteps(bundle, routeResult, startName, endName);
  }, [bundle, catalog, routeResult]);

  const highlightedStepPointsM = useMemo(() => {
    if (activeStepIndex === null) return null;
    return directionSteps[activeStepIndex]?.segmentPointsM ?? null;
  }, [activeStepIndex, directionSteps]);

  const placeShortcuts = useMemo(
    () => computeShortcutsForOrigin(bundle, catalog, selectedId),
    [bundle, catalog, selectedId],
  );
  const directionsShortcuts = useMemo(
    () => computeShortcutsForOrigin(bundle, catalog, startId),
    [bundle, catalog, startId],
  );

  const requestPreset = useCallback((mode: CameraViewMode) => {
    setWalkViewActive(false);
    setWalkPlaying(false);
    viewModeRef.current = mode;
    nonceRef.current += 1;
    setViewMode(mode);
    setCameraRequest({ kind: "preset", mode, nonce: nonceRef.current });
  }, []);

  const frameRoute = useCallback(
    (ptsWorld: [number, number, number][], forwardDirWorld?: [number, number]) => {
      setWalkViewActive(false);
      setWalkPlaying(false);
      nonceRef.current += 1;
      setCameraRequest({
        kind: "route",
        pointsWorld: ptsWorld,
        forwardDirWorld,
        mode: viewModeRef.current,
        nonce: nonceRef.current,
      });
    },
    [],
  );

  // Clear shortcut feedback whenever endpoints or selected store change.
  useEffect(() => {
    setShortcutFeedback(null);
  }, [startId, destinationId, selectedId]);

  // Auto-frame the full route when a new valid route is computed.
  useEffect(() => {
    if (!routeResult || routeResult.status !== "ok" || !activeRoutePointsWorld) {
      lastFramedRouteKeyRef.current = "";
      setActiveStepIndex(null);
      setWalkViewActive(false);
      setWalkPlaying(false);
      return;
    }
    const routeKey = `${routeResult.startFeatureId}->${routeResult.endFeatureId}`;
    if (routeKey !== lastFramedRouteKeyRef.current) {
      lastFramedRouteKeyRef.current = routeKey;
      setActiveStepIndex(null);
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

  const openPlaceDetail = useCallback(
    (id: string) => {
      setActiveField(null);
      setAutoFocusField(null);
      setPanelMode("place");
      focusFeature(id);
    },
    [focusFeature],
  );

  const resetRouteState = useCallback(() => {
    setStartId(null);
    setDestinationId(null);
    setActiveStepIndex(null);
    setShortcutFeedback(null);
    setWalkViewActive(false);
    setWalkPlaying(false);
    setWalkProgress(0);
    walkProgressRef.current = 0;
    setActiveField(null);
    setAutoFocusField(null);
  }, []);

  const handleBackFromPlace = useCallback(() => {
    setSelectedId(null);
    setShortcutFeedback(null);
    setPanelMode("search");
    requestPreset("top");
  }, [requestPreset]);

  const handleEntranceQuickStart = useCallback((entId: string) => {
    setStartId(entId);
    setDestinationId(null);
    setSelectedId(null);
    setReturnToPlaceId(null);
    setShortcutFeedback(null);
    setPanelMode("directions");
    setActiveField("end");
    setAutoFocusField("end");
  }, []);

  const handleStartDirectionsFromPlace = useCallback(() => {
    if (!selectedId) return;
    setReturnToPlaceId(selectedId);
    setDestinationId(selectedId);
    setStartId(null);
    setSelectedId(null);
    setShortcutFeedback(null);
    setPanelMode("directions");
    setActiveField("start");
    setAutoFocusField("start");
    requestPreset("top");
  }, [requestPreset, selectedId]);

  const handlePlaceShortcut = useCallback(
    (kind: ShortcutKind) => {
      if (!bundle || !routingIndex || !selectedId) return;
      const match = findNearestShortcut(bundle, routingIndex, selectedId, kind);
      if (!match) {
        setShortcutFeedback("No reachable indoor match found from this location.");
        return;
      }
      setShortcutFeedback(null);
      setReturnToPlaceId(selectedId);
      setStartId(selectedId);
      setDestinationId(match.featureId);
      setSelectedId(null);
      setActiveField(null);
      setAutoFocusField(null);
      setPanelMode("directions");
    },
    [bundle, routingIndex, selectedId],
  );

  const handleBackFromDirections = useCallback(() => {
    resetRouteState();
    const backId = returnToPlaceId;
    setReturnToPlaceId(null);
    if (backId && catalog.has(backId)) {
      openPlaceDetail(backId);
    } else {
      setPanelMode("search");
      requestPreset("top");
    }
  }, [catalog, openPlaceDetail, requestPreset, resetRouteState, returnToPlaceId]);

  const handleClearDirections = useCallback(() => {
    resetRouteState();
    setReturnToPlaceId(null);
    setPanelMode("search");
    requestPreset("top");
  }, [requestPreset, resetRouteState]);

  const handleDirectionsShortcut = useCallback(
    (kind: ShortcutKind) => {
      if (!bundle || !routingIndex || !startId) return;
      const match = findNearestShortcut(bundle, routingIndex, startId, kind);
      if (!match) {
        setShortcutFeedback("No reachable indoor match found from this departure.");
        return;
      }
      setShortcutFeedback(null);
      setDestinationId(match.featureId);
      setActiveField(null);
      setAutoFocusField(null);
    },
    [bundle, routingIndex, startId],
  );

  const handleSelectStart = useCallback((id: string | null) => {
    setStartId(id);
    setAutoFocusField(null);
    if (id === null) {
      setActiveField("start");
    }
  }, []);

  const handleSelectDestination = useCallback((id: string | null) => {
    setDestinationId(id);
    setAutoFocusField(null);
    if (id === null) {
      setActiveField("end");
    }
  }, []);

  // Hybrid map tap behavior matched to panelMode.
  const handleSelect = useCallback(
    (id: string) => {
      if (panelMode === "directions") {
        if (activeField === "start" || !startId) {
          setStartId(id);
          setAutoFocusField(null);
          setActiveField(destinationId ? null : "end");
          return;
        }
        if (activeField === "end" || !destinationId) {
          setDestinationId(id);
          setAutoFocusField(null);
          setActiveField(null);
          return;
        }
        // Both Departure & Destination filled and no field focused: inspect clicked store.
        resetRouteState();
        setReturnToPlaceId(null);
        openPlaceDetail(id);
        return;
      }
      openPlaceDetail(id);
    },
    [activeField, destinationId, openPlaceDetail, panelMode, resetRouteState, startId],
  );

  const handleClearCanvasSelection = useCallback(() => {
    if (panelMode === "place") {
      handleBackFromPlace();
      return;
    }
    if (panelMode === "directions") {
      setActiveField(null);
      setAutoFocusField(null);
    }
  }, [handleBackFromPlace, panelMode]);

  const handleSwap = useCallback(() => {
    setStartId(destinationId);
    setDestinationId(startId);
  }, [destinationId, startId]);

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

  const handleSelectDirectionStep = useCallback(
    (step: DirectionStep) => {
      if (!routeResult || routeResult.status !== "ok") return;
      if (activeStepIndex === step.index) {
        setActiveStepIndex(null);
        return;
      }
      setActiveStepIndex(step.index);

      if (walkViewActive && routeResult.totalDistanceM > 0) {
        const nextP = Math.max(0, Math.min(1, step.cumulativeStartM / routeResult.totalDistanceM));
        walkProgressRef.current = nextP;
        setWalkProgress(nextP);
        setWalkPlaying(false);
        return;
      }

      if (step.maneuver === "arrive") {
        const destInfo = catalog.get(routeResult.endFeatureId);
        if (destInfo) {
          nonceRef.current += 1;
          setCameraRequest({
            kind: "focus",
            worldPos: destInfo.worldPos,
            spanM: destInfo.spanM,
            topHeightM: destInfo.topHeightM,
            facingDirsWorld: destInfo.facingDirsWorld,
            nonce: nonceRef.current,
          });
        }
        return;
      }

      if (step.segmentPointsM.length >= 2) {
        const y = activeRouteElevationM + CORRIDOR_SLAB_HEIGHT + 0.72;
        const ptsWorld = step.segmentPointsM.map(([x, ym]) =>
          geoPointToWorld(x, ym, y, transform),
        );
        if (step.index === 0) {
          frameRoute(ptsWorld);
        } else {
          const first = ptsWorld[0];
          const last = ptsWorld[ptsWorld.length - 1];
          frameRoute(ptsWorld, [last[0] - first[0], last[2] - first[2]]);
        }
      }
    },
    [
      activeRouteElevationM,
      activeStepIndex,
      catalog,
      frameRoute,
      routeResult,
      transform,
      walkViewActive,
    ],
  );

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
      if (event.key !== "Escape") return;
      if (walkViewActive) {
        handleToggleWalkView();
      } else if (panelMode === "place") {
        handleBackFromPlace();
      } else if (activeField) {
        setActiveField(null);
        setAutoFocusField(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeField, handleBackFromPlace, handleToggleWalkView, panelMode, walkViewActive]);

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
        highlightedStepPointsM={highlightedStepPointsM}
        walkViewActive={walkViewActive}
        walkPlaying={walkPlaying}
        walkProgress={walkProgress}
        walkProgressRef={walkProgressRef}
        cameraRequest={cameraRequest}
        onHoverChange={setHoveredId}
        onSelect={handleSelect}
        onClearSelection={handleClearCanvasSelection}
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
        onChangeViewMode={requestPreset}
        onWallOpacityChange={setWallOpacity}
        onResetCamera={() => requestPreset("angled")}
        onSearchPick={openPlaceDetail}
        onEntranceQuickStart={handleEntranceQuickStart}
        onBackFromPlace={handleBackFromPlace}
        onFocusPlace={() => selectedId && focusFeature(selectedId)}
        onStartDirectionsFromPlace={handleStartDirectionsFromPlace}
        onPlaceShortcut={handlePlaceShortcut}
        onBackFromDirections={handleBackFromDirections}
        onActiveFieldChange={(field) => {
          setActiveField(field);
          if (field === null) {
            setAutoFocusField(null);
          }
        }}
        onSelectStart={handleSelectStart}
        onSelectDestination={handleSelectDestination}
        onSwap={handleSwap}
        onClearDirections={handleClearDirections}
        onFrameRoute={() => activeRoutePointsWorld && frameRoute(activeRoutePointsWorld)}
        onToggleWalkView={handleToggleWalkView}
        onSelectDirectionStep={handleSelectDirectionStep}
        onDirectionsShortcut={handleDirectionsShortcut}
        onRouteNearestEntrance={(exteriorEnd, entId) => {
          if (exteriorEnd === "start") {
            setStartId(entId);
          } else {
            setDestinationId(entId);
          }
        }}
        onRetry={reload}
      />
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
