import { useState } from "react";
import { ViewerStatusOverlay } from "./components";
import { useVenueBundle, useViewerParams } from "./hooks";
import { ArchitecturalScene, type CameraViewMode } from "./scene";

export function App() {
  const { venue, embed } = useViewerParams();
  const { status, bundle, error, reload } = useVenueBundle(venue);
  const [viewMode, setViewMode] = useState<CameraViewMode>("angled");
  const [resetNonce, setResetNonce] = useState(0);

  return (
    <main className="relative h-full w-full select-none overflow-hidden bg-[#f2f1ec]">
      <ArchitecturalScene bundle={bundle} viewMode={viewMode} resetNonce={resetNonce} />
      <ViewerStatusOverlay
        bundle={bundle}
        status={status}
        error={error}
        viewMode={viewMode}
        embed={embed}
        onChangeViewMode={setViewMode}
        onResetCamera={() => setResetNonce((prev) => prev + 1)}
        onRetry={reload}
      />
    </main>
  );
}

export default App;
