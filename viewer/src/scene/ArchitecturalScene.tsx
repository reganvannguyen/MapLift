import { Grid, OrbitControls } from "@react-three/drei";
import { Canvas, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";
import type { VenueBundle } from "../types";
import { FloorplanModel } from "./FloorplanModel";
import { computeVenueTransform, type VenueTransform } from "./geometry";

export type CameraViewMode = "angled" | "top";

interface CameraRigProps {
  transform: VenueTransform;
  viewMode: CameraViewMode;
  resetNonce: number;
  venueId: string | null;
}

function CameraRig({ transform, viewMode, resetNonce, venueId }: CameraRigProps) {
  const { camera } = useThree();
  const controlsRef = useRef<OrbitControlsImpl | null>(null);
  const lastSignatureRef = useRef<string>("");

  useEffect(() => {
    const signature = `${venueId ?? "none"}:${viewMode}:${resetNonce}`;
    if (signature === lastSignatureRef.current) {
      return;
    }
    lastSignatureRef.current = signature;

    const span = transform.maxSpanM;
    if (viewMode === "top") {
      camera.position.set(0, span * 1.15, 0.01);
    } else {
      camera.position.set(-span * 0.16, span * 0.42, span * 0.84);
    }
    camera.near = 0.5;
    camera.far = Math.max(1500, span * 6);
    camera.updateProjectionMatrix();

    if (controlsRef.current) {
      controlsRef.current.target.set(0, 0, 0);
      controlsRef.current.update();
    }
  }, [camera, resetNonce, transform.maxSpanM, venueId, viewMode]);

  return (
    <OrbitControls
      ref={controlsRef}
      makeDefault
      enableDamping
      dampingFactor={0.08}
      minDistance={12}
      maxDistance={Math.max(250, transform.maxSpanM * 2.4)}
      maxPolarAngle={Math.PI / 2 - 0.03}
    />
  );
}

interface ArchitecturalSceneProps {
  bundle: VenueBundle | null;
  viewMode: CameraViewMode;
  resetNonce: number;
}

const DEFAULT_BOUNDS: [number, number, number, number] = [0, 0, 445, 375];

export function ArchitecturalScene({
  bundle,
  viewMode,
  resetNonce,
}: ArchitecturalSceneProps) {
  const transform = useMemo(
    () => computeVenueTransform(bundle?.manifest.bounds_m ?? DEFAULT_BOUNDS),
    [bundle?.manifest.bounds_m],
  );
  const span = transform.maxSpanM;

  return (
    <Canvas
      shadows
      dpr={[1, 2]}
      camera={{ position: [-span * 0.16, span * 0.42, span * 0.84], fov: 36, near: 0.5, far: 3000 }}
      className="h-full w-full"
    >
      <color attach="background" args={["#f2f1ec"]} />
      <fog attach="fog" args={["#f2f1ec", span * 1.5, span * 3.8]} />

      <ambientLight intensity={0.78} />
      <hemisphereLight args={["#ffffff", "#d8d4ca", 0.48]} />
      <directionalLight
        position={[span * 0.55, span * 0.72, span * 0.35]}
        intensity={0.92}
        castShadow
        shadow-mapSize-width={2048}
        shadow-mapSize-height={2048}
        shadow-camera-left={-span * 0.68}
        shadow-camera-right={span * 0.68}
        shadow-camera-top={span * 0.68}
        shadow-camera-bottom={-span * 0.68}
        shadow-camera-near={10}
        shadow-camera-far={span * 2.4}
        shadow-bias={-0.0005}
      />
      <directionalLight position={[-span * 0.5, span * 0.4, -span * 0.45]} intensity={0.28} />

      <Grid
        position={[0, -1.22, 0]}
        args={[span * 3, span * 3]}
        cellSize={10}
        cellThickness={0.5}
        cellColor="#dad7ce"
        sectionSize={50}
        sectionThickness={0.95}
        sectionColor="#bcb8ac"
        fadeDistance={span * 1.85}
        fadeStrength={1.25}
        infiniteGrid
      />

      {bundle && <FloorplanModel bundle={bundle} transform={transform} />}

      <CameraRig
        transform={transform}
        viewMode={viewMode}
        resetNonce={resetNonce}
        venueId={bundle?.manifest.venue_id ?? null}
      />
    </Canvas>
  );
}
