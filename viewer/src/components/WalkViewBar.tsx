interface WalkViewBarProps {
  playing: boolean;
  progress: number;
  totalDistanceM: number;
  onTogglePlay: () => void;
  onPrevWaypoint: () => void;
  onNextWaypoint: () => void;
  onScrub: (progress: number) => void;
  onExit: () => void;
}

export function WalkViewBar({
  playing,
  progress,
  totalDistanceM,
  onTogglePlay,
  onPrevWaypoint,
  onNextWaypoint,
  onScrub,
  onExit,
}: WalkViewBarProps) {
  const walkedM = Math.round(progress * totalDistanceM);

  return (
    <div className="pointer-events-auto absolute bottom-5 left-1/2 z-30 flex w-[min(92vw,420px)] -translate-x-1/2 items-center gap-2 rounded-2xl border border-slate-300/90 bg-white/92 px-3 py-2 shadow-lg backdrop-blur-md">
      <button
        type="button"
        onClick={onPrevWaypoint}
        title="Previous turn"
        className="rounded-lg border border-slate-300/80 bg-white px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
      >
        ‹
      </button>
      <button
        type="button"
        onClick={onTogglePlay}
        className="rounded-lg bg-blue-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-blue-700"
      >
        {playing ? "Pause" : "Play"}
      </button>
      <button
        type="button"
        onClick={onNextWaypoint}
        title="Next turn"
        className="rounded-lg border border-slate-300/80 bg-white px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
      >
        ›
      </button>
      <input
        type="range"
        min={0}
        max={1}
        step={0.005}
        value={progress}
        onChange={(e) => onScrub(Number(e.target.value))}
        aria-label="Route walk progress"
        className="h-1.5 min-w-0 flex-1 accent-blue-600"
      />
      <span className="w-12 shrink-0 text-right font-mono text-[10px] text-slate-600">
        {walkedM} m
      </span>
      <button
        type="button"
        onClick={onExit}
        className="rounded-lg border border-slate-300/80 bg-slate-100 px-2 py-1 text-[10px] font-medium text-slate-700 hover:bg-slate-200"
      >
        Exit
      </button>
    </div>
  );
}
