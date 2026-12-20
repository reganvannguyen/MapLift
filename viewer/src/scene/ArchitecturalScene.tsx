import { Edges, Grid, OrbitControls } from "@react-three/drei";
import { Canvas } from "@react-three/fiber";

/**
 * Light translucent architectural massing used purely to verify lighting,
 * edge linework, and camera controls until real GeoJSON rendering lands in Issue #12.
 */
function PlaceholderMassing() {
  return (
    <group position={[0, 0, 0]}>
      {/* Base floor slab */}
      <mesh position={[0, 0.04, 0]} receiveShadow>
        <boxGeometry args={[12, 0.08, 9]} />
        <meshStandardMaterial color="#e8e5dd" roughness={0.95} metalness={0} />
        <Edges color="#94a3b8" />
      </mesh>

      {/* Translucent anchor volume */}
      <mesh position={[-3, 1.8, -1.5]} castShadow receiveShadow>
        <boxGeometry args={[4.2, 3.4, 4]} />
        <meshStandardMaterial
          color="#cbd5e1"
          transparent
          opacity={0.45}
          roughness={0.5}
          metalness={0.05}
        />
        <Edges color="#334155" />
      </mesh>

      {/* Translucent inline volume */}
      <mesh position={[2.6, 1.35, 1.2]} castShadow receiveShadow>
        <boxGeometry args={[4.8, 2.5, 3.2]} />
        <meshStandardMaterial
          color="#e2e8f0"
          transparent
          opacity={0.5}
          roughness={0.55}
          metalness={0.02}
        />
        <Edges color="#475569" />
      </mesh>
    </group>
  );
}

export function ArchitecturalScene() {
  return (
    <Canvas
      shadows
      dpr={[1, 2]}
      camera={{ position: [14, 12, 14], fov: 40, near: 0.1, far: 1000 }}
      className="h-full w-full"
    >
      <color attach="background" args={["#f3f2ee"]} />
      <fog attach="fog" args={["#f3f2ee", 45, 140]} />

      <ambientLight intensity={0.85} />
      <directionalLight
        position={[18, 28, 16]}
        intensity={0.9}
        castShadow
        shadow-mapSize-width={1024}
        shadow-mapSize-height={1024}
      />

      <Grid
        position={[0, 0, 0]}
        args={[80, 80]}
        cellSize={1}
        cellThickness={0.5}
        cellColor="#d8d5cc"
        sectionSize={5}
        sectionThickness={0.9}
        sectionColor="#bab6aa"
        fadeDistance={70}
        fadeStrength={1.2}
        infiniteGrid
      />

      <PlaceholderMassing />

      <OrbitControls
        makeDefault
        enableDamping
        dampingFactor={0.08}
        minDistance={4}
        maxDistance={120}
        maxPolarAngle={Math.PI / 2 - 0.05}
      />
    </Canvas>
  );
}
