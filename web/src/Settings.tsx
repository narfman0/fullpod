import { useEffect } from "react";
import { updateSettings, useMotionEnabled, useSettings, type MotionSetting, type TapSetting } from "./settings";

/**
 * The settings sheet: every preference in one place (they used to be scattered
 * across the game header and ad-hoc localStorage keys). Opened from the game
 * header and the lobby's account bar.
 */
export function SettingsSheet({ onClose, inGame }: { onClose: () => void; inGame?: boolean }) {
  const s = useSettings();
  const motionOn = useMotionEnabled();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const motionChoice = (v: MotionSetting, label: string, hint: string) => (
    <button key={v} type="button" className={`seg ${s.motion === v ? "on" : ""}`} title={hint} onClick={() => updateSettings({ motion: v })}>
      {label}
    </button>
  );
  // Per-area multipliers on top of the overall card size.
  const areaScale = (k: "handScale" | "boardScale" | "ringScale", label: string) => (
    <label className="setting-area" key={k}>
      <span>
        {label} <span className="muted">· ×{s[k]}</span>
      </span>
      <input type="range" min={0.5} max={2} step={0.25} value={s[k]} onChange={(e) => updateSettings({ [k]: Number(e.target.value) })} />
    </label>
  );
  const tapChoice = (v: TapSetting, label: string, hint: string) => (
    <button key={v} type="button" className={`seg ${s.tap === v ? "on" : ""}`} title={hint} onClick={() => updateSettings({ tap: v })}>
      {label}
    </button>
  );
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet settings-sheet" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Settings">
        <div className="sheet-grip" />
        <div className="sheet-title">
          <span className="sheet-name">Settings</span>
          <span className="sheet-cost">saved in this browser</span>
        </div>

        <div className="setting">
          <div className="setting-label">
            Motion
            <span className="muted"> · cards moving to the stack, attacks, life ticks</span>
          </div>
          <div className="segmented">
            {motionChoice("system", "System", "Follow the operating system's reduce-motion preference")}
            {motionChoice("on", "On", "Always animate")}
            {motionChoice("off", "Off", "Never animate — a real off, not a slower on")}
          </div>
          <div className="setting-hint muted">
            {s.motion === "system" ? (motionOn ? "Your system allows motion, so it's on." : "Your system asks for reduced motion, so it's off.") : motionOn ? "Motion is on." : "Motion is off."}
          </div>
        </div>

        <div className="setting">
          <label className="setting-label" htmlFor="set-card-scale">
            Card size <span className="muted">· ×{s.cardScale}</span>
          </label>
          <input id="set-card-scale" type="range" min={0.75} max={3} step={0.25} value={s.cardScale} onChange={(e) => updateSettings({ cardScale: Number(e.target.value) })} />
          <div className="setting-sub">
            {areaScale("handScale", "Hand")}
            {areaScale("boardScale", "My battlefield")}
            {areaScale("ringScale", "Opponents")}
          </div>
        </div>

        <div className="setting">
          <div className="setting-label">
            Tapped cards
            <span className="muted"> · how far a tapped card turns</span>
          </div>
          <div className="segmented">
            {tapChoice("tilt", "Tilt", "A slight tilt — tapped rows keep their width on a phone")}
            {tapChoice("45", "45°", "Halfway")}
            {tapChoice("90", "90°", "A quarter turn, like paper")}
          </div>
        </div>

        <div className="setting">
          <label className="setting-check">
            <input type="checkbox" checked={s.fullControl} onChange={(e) => updateSettings({ fullControl: e.target.checked })} />
            <span>
              Full control
              <span className="muted"> · ask at every priority window, not only main phases, blocks, end step and a non-empty stack{inGame ? " (applies now)" : ""}</span>
            </span>
          </label>
        </div>

        <div className="setting">
          <label className="setting-check">
            <input type="checkbox" checked={s.showMats} onChange={(e) => updateSettings({ showMats: e.target.checked })} />
            <span>
              Show opponents' mats
              <span className="muted"> · their playmats on their boards; off is the plain felt for everyone but you. Yours is in Account.</span>
            </span>
          </label>
        </div>

        <button className="sheet-close" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
