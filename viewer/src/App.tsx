import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { SelectionCard, ViewerStatusOverlay } from "./components";
import { useVenueBundle, useViewerParams } from "./hooks";
import {
  ArchitecturalScene,
  buildFeatureCatalog,
  computeVenueTransform,
  type CameraGoalRequest,
  type CameraViewMode,
} from "./scene";

const DEFAULT_BOUNDS: [number, number, number, number] = [0, 0, 445, 375];

export function App() {
  const { venue, from, to, embed } = useViewerParams();
  const { status, bundle, error, reload } = useVenueBundle(venue);

  const [viewMode, setViewMode] = useState<CameraViewMode>("angled");
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [startId, setStartId] = useState<string | null>(null);
  const [destinationId, setDestinationId] = useState<string | null>(null);
  const [cameraRequest, setCameraRequest] = useState<CameraGoalRequest>({
    kind: "preset",
    mode: "angled",
    nonce: 0,
  });

  const nonceRef = useRef(0);
  const appliedUrlIdsRef = useRef<string | null>(null);

  const transform = useMemo(
    () => computeVenueTransform(bundle?.manifest.bounds_m ?? DEFAULT_BOUNDS),
    [bundle?.manifest.bounds_m],
  );
  const catalog = useMemo(
    () => (bundle ? buildFeatureCatalog(bundle, transform) : new Map()),
    [bundle, transform],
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

  const requestPreset = useCallback((mode: CameraViewMode) => {
    nonceRef.current += 1;
    setViewMode(mode);
    setCameraRequest({ kind: "preset", mode, nonce: nonceRef.current });
  }, []);

  const focusFeature = useCallback(
    (id: string) => {
      const info = catalog.get(id);
      if (!info) return;
      setSelectedId(id);
      nonceRef.current += 1;
      setCameraRequest({
        kind: "focus",
        worldPos: info.worldPos,
        spanM: info.spanM,
        topHeightM: info.topHeightM,
        nonce: nonceRef.current,
      });
    },
    [catalog],
  );

  const handleSelect = useCallback(
    (id: string) => {
      focusFeature(id);
    },
    [focusFeature],
  );

  const handleClearSelection = useCallback(() => {
    setSelectedId(null);
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setSelectedId(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const selectedFeature = selectedId ? (catalog.get(selectedId) ?? null) : null;
  const startFeature = startId ? (catalog.get(startId) ?? null) : null;
  const destinationFeature = destinationId ? (catalog.get(destinationId) ?? null) : null;

  return (
    <main className="relative h-full w-full select-none overflow-hidden bg-[#f2f1ec]">
      <ArchitecturalScene
        bundle={bundle}
        transform={transform}
        catalog={catalog}
        hoveredId={hoveredId}
        selectedId={selectedId}
        startId={startId}
        destinationId={destinationId}
        cameraRequest={cameraRequest}
        onHoverChange={setHoveredId}
        onSelect={handleSelect}
        onClearSelection={handleClearSelection}
      />
      <ViewerStatusOverlay
        bundle={bundle}
        status={status}
        error={error}
        viewMode={viewMode}
        embed={embed}
        startFeature={startFeature}
        destinationFeature={destinationFeature}
        onChangeViewMode={requestPreset}
        onResetCamera={() => requestPreset("angled")}
        onFocusFeature={focusFeature}
        onClearStart={() => setStartId(null)}
        onClearDestination={() => setDestinationId(null)}
        onRetry={reload}
      />
      {selectedFeature && status === "ready" && (
        <SelectionCard
          feature={selectedFeature}
          isStart={selectedFeature.id === startId}
          isDestination={selectedFeature.id === destinationId}
          onFocus={() => focusFeature(selectedFeature.id)}
          onToggleStart={() =>
            setStartId((prev) => (prev === selectedFeature.id ? null : selectedFeature.id))
          }
          onToggleDestination={() =>
            setDestinationId((prev) => (prev === selectedFeature.id ? null : selectedFeature.id))
          }
          onClose={handleClearSelection}
        />
      )}
    </main>
  );
}

export default App;
