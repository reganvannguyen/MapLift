import { ScaffoldOverlay } from "./components";
import { ArchitecturalScene } from "./scene";

export function App() {
  return (
    <main className="relative h-full w-full select-none overflow-hidden">
      <ArchitecturalScene />
      <ScaffoldOverlay />
    </main>
  );
}

export default App;
