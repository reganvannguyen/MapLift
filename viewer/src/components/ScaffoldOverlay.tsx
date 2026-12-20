export function ScaffoldOverlay() {
  return (
    <header className="pointer-events-none absolute top-4 left-4 z-10 max-w-xs rounded-xl border border-slate-300/80 bg-white/75 px-4 py-3 shadow-sm backdrop-blur-md">
      <h1 className="text-sm font-semibold tracking-tight text-slate-900">MapLift</h1>
      <p className="text-xs text-slate-600">3D Viewer Scaffold</p>
      <p className="mt-1.5 text-[11px] leading-snug text-slate-500">
        Drag to orbit · Scroll/pinch to zoom · Right-drag to pan
      </p>
    </header>
  );
}
