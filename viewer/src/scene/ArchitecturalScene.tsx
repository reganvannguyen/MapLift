import { Grid, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";
import type { Position2D, VenueBundle } from "../types";
import type { MapFeatureInfo } from "./features";
import { FloorplanLabels } from "./FloorplanLabels";
import { FloorplanModel } from "./FloorplanModel";
import type { VenueTransform } from "./geometry";
import { RouteRibbon } from "./RouteRibbon";

export type CameraViewMode = "angled" | "top";

export type CameraGoalRequest =
  | { kind: "preset"; mode: CameraViewMode; nonce: number }
  | {
      kind: "focus";
      worldPos: [number, number, number];
      spanM: number;
      topHeightM: number;
      facingDirsWorld?: Array<[number, number]>;
      nonce: number;
    }
  | {
      kind: "route";
      pointsWorld: [number, number, number][];
      nonce: number;
    };

interface CameraRigProps {
  transform: VenueTransform;
  cameraRequest: CameraGoalRequest;
  venueId: string | null;
  walkPointsWorld: [number, number, number][] | null;
  walkViewActive: boolean;
  walkPlaying: boolean;
  walkProgress: number;
  walkProgressRef: React.MutableRefObject<number>;
  onWalkProgressChange: (p: number) => void;
  onWalkFinish: () => void;
  onExitWalkView: () => void;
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

interface PolylineSampler {
  pts: THREE.Vector3[];
  cumLen: number[];
  totalLen: number;
}

function buildPolylineSampler(pointsWorld: [number, number, number][]): PolylineSampler | null {
  if (pointsWorld.length < 2) return null;
  const pts = pointsWorld.map(([x, y, z]) => new THREE.Vector3(x, y, z));
  const cumLen: number[] = [0];
  for (let i = 1; i < pts.length; i += 1) {
    cumLen.push(cumLen[i - 1] + pts[i].distanceTo(pts[i - 1]));
  }
  const totalLen = cumLen[cumLen.length - 1];
  if (totalLen < 0.5) return null;
  return { pts, cumLen, totalLen };
}

function samplePolyline(sampler: PolylineSampler, dist: number, out: THREE.Vector3): THREE.Vector3 {
  const clamped = Math.max(0, Math.min(sampler.totalLen, dist));
  const { pts, cumLen } = sampler;
  for (let i = 1; i < cumLen.length; i += 1) {
    if (clamped <= cumLen[i] || i === cumLen.length - 1) {
      const segLen = Math.max(1e-6, cumLen[i] - cumLen[i - 1]);
      const t = (clamped - cumLen[i - 1]) / segLen;
      return out.lerpVectors(pts[i - 1], pts[i], t);
    }
  }
  return out.copy(pts[pts.length - 1]);
}

function CameraRig({
  transform,
  cameraRequest,
  venueId,
  walkPointsWorld,
  walkViewActive,
  walkPlaying,
  walkProgress,
  walkProgressRef,
  onWalkProgressChange,
  onWalkFinish,
  onExitWalkView,
}: CameraRigProps) {
  const { camera, size } = useThree();
  const controlsRef = useRef<OrbitControlsImpl | null>(null);
  const animGoalRef = useRef<AnimGoal | null>(null);
  const initializedVenueRef = useRef<string | null>(null);
  const lastNonceRef = useRef<number>(-1);
  const lastUiSyncMsRef = useRef(0);

  const sampler = useMemo(
    () => (walkPointsWorld ? buildPolylineSampler(walkPointsWorld) : null),
    [walkPointsWorld],
  );

  // Keep ref in sync whenever user scrubs slider or hits Prev/Next.
  useEffect(() => {
    walkProgressRef.current = walkProgress;
  }, [walkProgress, walkProgressRef]);

  useEffect(() => {
    const span = transform.maxSpanM;
    camera.near = 0.5;
    camera.far = Math.max(1500, span * 6);
    camera.updateProjectionMatrix();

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

    if (cameraRequest.kind === "route") {
      const pts = cameraRequest.pointsWorld;
      if (pts.length === 0) return;

      const start = pts[0];
      const end = pts[pts.length - 1];
      const fwd = new THREE.Vector3(end[0] - start[0], 0, end[2] - start[2]);
      if (fwd.lengthSq() < 4) {
        for (let i = 1; i < pts.length; i += 1) {
          const dx = pts[i][0] - start[0];
          const dz = pts[i][2] - start[2];
          if (dx * dx + dz * dz >= 4) {
            fwd.set(dx, 0, dz);
            break;
          }
        }
      }
      if (fwd.lengthSq() < 1e-4) {
        fwd.set(0, 0, -1);
      } else {
        fwd.normalize();
      }

      // Project route points onto the Start -> Destination frame so the whole path
      // flows forward (bottom-to-top) and fits comfortably inside the viewport.
      const right = new THREE.Vector3(-fwd.z, 0, fwd.x);
      let minU = Infinity;
      let maxU = -Infinity;
      let minV = Infinity;
      let maxV = -Infinity;
      for (const [x, , z] of pts) {
        const rx = x - start[0];
        const rz = z - start[2];
        const u = rx * fwd.x + rz * fwd.z;
        const v = rx * right.x + rz * right.z;
        if (u < minU) minU = u;
        if (u > maxU) maxU = u;
        if (v < minV) minV = v;
        if (v > maxV) maxV = v;
      }

      const uMin = minU - 14;
      const uMax = maxU + 18;
      const vMin = minV - 14;
      const vMax = maxV + 14;
      const alongSpan = uMax - uMin;
      const sideSpan = vMax - vMin;
      const alongHalf = Math.max(26, alongSpan * 0.5);
      const sideHalf = Math.max(26, sideSpan * 0.5);

      // Bias slightly toward Start so Start's marker and label never clip the bottom edge.
      const uCenter = uMin + alongSpan * 0.46;
      const midV = (vMin + vMax) * 0.5;

      const fovDeg = (camera as THREE.PerspectiveCamera).fov || 36;
      const tanHalfV = Math.tan(((fovDeg * Math.PI) / 180) * 0.5);
      const aspect = Math.max(0.6, size.width / Math.max(1, size.height));
      const tanHalfH = tanHalfV * aspect;

      const pitchRad = 0.62; // ~35.5° above horizontal
      const cosP = Math.cos(pitchRad);
      const sinP = Math.sin(pitchRad);
      const vFill = 0.72;
      const hFill = size.width >= 768 ? 0.62 : 0.76;

      const distVert = alongHalf * (cosP + sinP / (vFill * tanHalfV));
      const distHoriz = alongHalf * cosP + sideHalf / (hFill * tanHalfH);
      const dist = Math.max(115, Math.min(span * 1.75, Math.max(distVert, distHoriz)));

      // On desktop viewports, nudge target slightly left so the route sits cleanly
      // in the open canvas to the right of the floating top-left route card.
      const sidebarShift = size.width >= 768 ? -dist * 0.055 : 0;
      const target = new THREE.Vector3(
        start[0] + fwd.x * uCenter + right.x * (midV + sidebarShift),
        2,
        start[2] + fwd.z * uCenter + right.z * (midV + sidebarShift),
      );
      const horiz = dist * cosP;
      const elev = dist * sinP;

      animGoalRef.current = {
        target,
        position: new THREE.Vector3(target.x - fwd.x * horiz, elev, target.z - fwd.z * horiz),
      };
      return;
    }

    // Elevated front-facing 3/4 view (~40-64 m away, ~28° above floor) aligned with
    // the store's hallway entrance so it feels like approaching from the corridor.
    const [wx, , wz] = cameraRequest.worldPos;
    const target = new THREE.Vector3(wx, Math.max(2, cameraRequest.topHeightM * 0.35), wz);
    const focusDist = Math.max(40, Math.min(64, cameraRequest.spanM * 1.35 + 32));

    const currentDir = new THREE.Vector3().subVectors(camera.position, target);
    currentDir.y = 0;
    if (currentDir.lengthSq() < 1) {
      currentDir.set(-0.22, 0, 0.97);
    } else {
      currentDir.normalize();
    }

    let viewDir = currentDir;
    const facingDirs = cameraRequest.facingDirsWorld;
    if (facingDirs && facingDirs.length > 0) {
      let bestDir = facingDirs[0];
      let bestDot = -Infinity;
      for (const d of facingDirs) {
        const dot = d[0] * currentDir.x + d[1] * currentDir.z;
        if (dot > bestDot) {
          bestDot = dot;
          bestDir = d;
        }
      }
      const [fx, fz] = bestDir;
      // Add a subtle 10° 3/4 horizontal angle toward the user's current side for depth.
      const sideSign = currentDir.x * -fz + currentDir.z * fx >= 0 ? 1 : -1;
      const angle = sideSign * 0.17;
      const cosA = Math.cos(angle);
      const sinA = Math.sin(angle);
      viewDir = new THREE.Vector3(fx * cosA - fz * sinA, 0, fx * sinA + fz * cosA).normalize();
    }

    const pitchRad = 0.49; // ~28° above horizontal so camera clears opposite-side walls
    const horizDist = focusDist * Math.cos(pitchRad);
    const elevY = Math.max(19, focusDist * Math.sin(pitchRad));
    animGoalRef.current = {
      position: new THREE.Vector3(
        target.x + viewDir.x * horizDist,
        elevY,
        target.z + viewDir.z * horizDist,
      ),
      target,
    };
  }, [camera, cameraRequest, size.height, size.width, transform.maxSpanM, venueId]);

  const tmpBack = useMemo(() => new THREE.Vector3(), []);
  const tmpAhead = useMemo(() => new THREE.Vector3(), []);
  const tmpCamGoal = useMemo(() => new THREE.Vector3(), []);
  const tmpTargetGoal = useMemo(() => new THREE.Vector3(), []);

  useFrame((_, delta) => {
    const controls = controlsRef.current;
    if (!controls) return;
    const dt = Math.min(delta, 0.05);

    if (walkViewActive && sampler) {
      animGoalRef.current = null;
      let dist = walkProgressRef.current * sampler.totalLen;

      if (walkPlaying) {
        dist += dt * 22; // Crisp ~22 m/s preview pace along the hallway centerline
        if (dist >= sampler.totalLen) {
          dist = sampler.totalLen;
          walkProgressRef.current = 1;
          onWalkProgressChange(1);
          onWalkFinish();
        } else {
          const nextP = dist / sampler.totalLen;
          walkProgressRef.current = nextP;
          const now = performance.now();
          if (now - lastUiSyncMsRef.current > 80) {
            lastUiSyncMsRef.current = now;
            onWalkProgressChange(nextP);
          }
        }
      }

      samplePolyline(sampler, Math.max(0, dist - 7.5), tmpBack);
      samplePolyline(sampler, Math.min(sampler.totalLen, dist + 24), tmpAhead);
      tmpCamGoal.set(tmpBack.x, 6.2, tmpBack.z);
      tmpTargetGoal.set(tmpAhead.x, 2.8, tmpAhead.z);

      const t = 1 - Math.exp(-5.5 * dt);
      camera.position.lerp(tmpCamGoal, t);
      controls.target.lerp(tmpTargetGoal, t);
      controls.update();
      return;
    }

    const goal = animGoalRef.current;
    if (!goal) return;

    const t = 1 - Math.exp(-6.5 * dt);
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
      minDistance={10}
      maxDistance={Math.max(300, transform.maxSpanM * 2.6)}
      maxPolarAngle={Math.PI / 2 - 0.03}
      onStart={() => {
        animGoalRef.current = null;
        if (walkViewActive) {
          onExitWalkView();
        }
      }}
    />
  );
}

interface ArchitecturalSceneProps {
  bundle: VenueBundle | null;
  transform: VenueTransform;
  catalog: Map<string, MapFeatureInfo>;
  wallOpacity: number;
  hoveredId: string | null;
  selectedId: string | null;
  startId: string | null;
  destinationId: string | null;
  activeRoutePointsM: Position2D[] | null;
  activeRoutePointsWorld: [number, number, number][] | null;
  activeRouteElevationM: number;
  walkViewActive: boolean;
  walkPlaying: boolean;
  walkProgress: number;
  walkProgressRef: React.MutableRefObject<number>;
  cameraRequest: CameraGoalRequest;
  onHoverChange: (id: string | null) => void;
  onSelect: (id: string) => void;
  onClearSelection: () => void;
  onWalkProgressChange: (p: number) => void;
  onWalkFinish: () => void;
  onExitWalkView: () => void;
}

export function ArchitecturalScene({
  bundle,
  transform,
  catalog,
  wallOpacity,
  hoveredId,
  selectedId,
  startId,
  destinationId,
  activeRoutePointsM,
  activeRoutePointsWorld,
  activeRouteElevationM,
  walkViewActive,
  walkPlaying,
  walkProgress,
  walkProgressRef,
  cameraRequest,
  onHoverChange,
  onSelect,
  onClearSelection,
  onWalkProgressChange,
  onWalkFinish,
  onExitWalkView,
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
            wallOpacity={wallOpacity}
            hoveredId={hoveredId}
            selectedId={selectedId}
            startId={startId}
            destinationId={destinationId}
            onHoverChange={onHoverChange}
            onSelect={onSelect}
          />
          {activeRoutePointsM && activeRoutePointsM.length >= 2 && (
            <RouteRibbon
              pointsM={activeRoutePointsM}
              elevationM={activeRouteElevationM}
              transform={transform}
            />
          )}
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
        walkPointsWorld={activeRoutePointsWorld}
        walkViewActive={walkViewActive}
        walkPlaying={walkPlaying}
        walkProgress={walkProgress}
        walkProgressRef={walkProgressRef}
        onWalkProgressChange={onWalkProgressChange}
        onWalkFinish={onWalkFinish}
        onExitWalkView={onExitWalkView}
      />
    </Canvas>
  );
}
