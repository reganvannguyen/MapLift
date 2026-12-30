import { Grid, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useEffect, useRef } from "react";
import * as THREE from "three";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";
import type { VenueBundle } from "../types";
import type { MapFeatureInfo } from "./features";
import { FloorplanLabels } from "./FloorplanLabels";
import { FloorplanModel } from "./FloorplanModel";
import type { VenueTransform } from "./geometry";

export type CameraViewMode = "angled" | "top";

export type CameraGoalRequest =
  | { kind: "preset"; mode: CameraViewMode; nonce: number }
  | {
      kind: "focus";
      worldPos: [number, number, number];
      spanM: number;
      topHeightM: number;
      nonce: number;
    };

interface CameraRigProps {
  transform: VenueTransform;
  cameraRequest: CameraGoalRequest;
  venueId: string | null;
}

interface AnimGoal {
  position: THREE.Vector3;
  target: THREE.Vector3;
}

function presetPose(mode: CameraViewMode, span: number): AnimGoal {
  if (mode === "top") {
    return {
      position: new THREE.Vector3(0, span * 1.15, 0.01),
      target: new THREE.Vector3(0, 0, 0),
    };
  }
  return {
    position: new THREE.Vector3(-span * 0.16, span * 0.42, span * 0.84),
    target: new THREE.Vector3(0, 0, 0),
  };
}

function CameraRig({ transform, cameraRequest, venueId }: CameraRigProps) {
  const { camera } = useThree();
  const controlsRef = useRef<OrbitControlsImpl | null>(null);
  const animGoalRef = useRef<AnimGoal | null>(null);
  const initializedVenueRef = useRef<string | null>(null);
  const lastNonceRef = useRef<number>(-1);

  useEffect(() => {
    const span = transform.maxSpanM;
    camera.near = 0.5;
    camera.far = Math.max(1500, span * 6);
    camera.updateProjectionMatrix();

    // Snap immediately when a new venue first finishes loading.
    if (venueId && initializedVenueRef.current !== venueId) {
      initializedVenueRef.current = venueId;
      lastNonceRef.current = cameraRequest.nonce;
      const pose = presetPose("angled", span);
      camera.position.copy(pose.position);
      if (controlsRef.current) {
        controlsRef.current.target.copy(pose.target);
        controlsRef.current.update();
      }
      animGoalRef.current = null;
      return;
    }

    if (cameraRequest.nonce === lastNonceRef.current) {
      return;
    }
    lastNonceRef.current = cameraRequest.nonce;

    if (cameraRequest.kind === "preset") {
      animGoalRef.current = presetPose(cameraRequest.mode, span);
      return;
    }

    // Smooth low-angle corridor fly-in (~35-65 m away) framing the selected storefront.
    const [wx, , wz] = cameraRequest.worldPos;
    const target = new THREE.Vector3(wx, Math.max(2, cameraRequest.topHeightM * 0.35), wz);
    const focusDist = Math.max(40, Math.min(72, cameraRequest.spanM * 1.4 + 30));

    const currentOffset = new THREE.Vector3().subVectors(camera.position, target);
    currentOffset.y = 0;
    if (currentOffset.lengthSq() < 1) {
      currentOffset.set(-0.22, 0, 0.97);
    } else {
      currentOffset.normalize();
    }

    const pitchRad = 0.44; // ~25° above horizontal for strong 3D storefront framing
    const horizDist = focusDist * Math.cos(pitchRad);
    const elevY = Math.max(16, focusDist * Math.sin(pitchRad));
    const position = new THREE.Vector3(
      target.x + currentOffset.x * horizDist,
      elevY,
      target.z + currentOffset.z * horizDist,
    );
    animGoalRef.current = { position, target };
  }, [camera, cameraRequest, transform.maxSpanM, venueId]);

  useFrame((_, delta) => {
    const goal = animGoalRef.current;
    const controls = controlsRef.current;
    if (!goal || !controls) {
      return;
    }

    const t = 1 - Math.exp(-6.5 * Math.min(delta, 0.05));
    camera.position.lerp(goal.position, t);
    controls.target.lerp(goal.target, t);
    controls.update();

    if (
      camera.position.distanceTo(goal.position) < 0.25 &&
      controls.target.distanceTo(goal.target) < 0.25
    ) {
      camera.position.copy(goal.position);
      controls.target.copy(goal.target);
      controls.update();
      animGoalRef.current = null;
    }
  });

  return (
    <OrbitControls
      ref={controlsRef}
      makeDefault
      enableDamping
      dampingFactor={0.08}
      minDistance={12}
      maxDistance={Math.max(250, transform.maxSpanM * 2.4)}
      maxPolarAngle={Math.PI / 2 - 0.03}
      onStart={() => {
        animGoalRef.current = null;
      }}
    />
  );
}

interface ArchitecturalSceneProps {
  bundle: VenueBundle | null;
  transform: VenueTransform;
  catalog: Map<string, MapFeatureInfo>;
  hoveredId: string | null;
  selectedId: string | null;
  startId: string | null;
  destinationId: string | null;
  cameraRequest: CameraGoalRequest;
  onHoverChange: (id: string | null) => void;
  onSelect: (id: string) => void;
  onClearSelection: () => void;
}

export function ArchitecturalScene({
  bundle,
  transform,
  catalog,
  hoveredId,
  selectedId,
  startId,
  destinationId,
  cameraRequest,
  onHoverChange,
  onSelect,
  onClearSelection,
}: ArchitecturalSceneProps) {
  const span = transform.maxSpanM;

  return (
    <Canvas
      shadows
      dpr={[1, 2]}
      camera={{ position: [-span * 0.16, span * 0.42, span * 0.84], fov: 36, near: 0.5, far: 3000 }}
      className="h-full w-full"
      onPointerMissed={() => onClearSelection()}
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

      {bundle && (
        <>
          <FloorplanModel
            bundle={bundle}
            transform={transform}
            hoveredId={hoveredId}
            selectedId={selectedId}
            startId={startId}
            destinationId={destinationId}
            onHoverChange={onHoverChange}
            onSelect={onSelect}
          />
          <FloorplanLabels
            catalog={catalog}
            hoveredId={hoveredId}
            selectedId={selectedId}
            startId={startId}
            destinationId={destinationId}
          />
        </>
      )}

      <CameraRig
        transform={transform}
        cameraRequest={cameraRequest}
        venueId={bundle?.manifest.venue_id ?? null}
      />
    </Canvas>
  );
}
