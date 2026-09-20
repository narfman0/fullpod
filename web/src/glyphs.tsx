// The glyph map: one drawing per meaning, everywhere (docs/board-ui.md
// "Glyphs"). Secondary actions that every screen repeats — share, report,
// hide, settings, account, sign out, an idea, edit — are a glyph with the
// words kept as `title` and `aria-label`; the primary action of a row
// (Watch, Rejoin, Resume, Play) stays a word. Inline SVG on `currentColor`
// at 1em, because the share glyph in particular has no Unicode form that
// renders alike on Fedora, Android and iOS. Generic UI shapes only — no
// mark of anyone's (plan §07).
import type { ReactNode } from "react";

export type GlyphName = "share" | "report" | "hide" | "unhide" | "account" | "settings" | "signout" | "idea" | "edit" | "check" | "open";

const PATHS: Record<GlyphName, ReactNode> = {
  // The box with the arrow out of its top: "send this somewhere".
  share: (
    <>
      <path d="M12 3v12" />
      <path d="m8 7 4-4 4 4" />
      <path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7" />
    </>
  ),
  // A flag on its pole.
  report: (
    <>
      <path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z" />
      <path d="M4 22v-7" />
    </>
  ),
  // An eye; "hide" is the eye struck through, "unhide" the eye open.
  hide: (
    <>
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" />
      <circle cx="12" cy="12" r="3" />
      <path d="m3 3 18 18" />
    </>
  ),
  unhide: (
    <>
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  account: (
    <>
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21a8 8 0 0 1 16 0" />
    </>
  ),
  // A cog: eight teeth on a ring.
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.2 2.2M16.9 16.9l2.2 2.2M4.9 19.1l2.2-2.2M16.9 7.1l2.2-2.2" />
      <circle cx="12" cy="12" r="7" />
    </>
  ),
  // An arrow leaving through a door frame.
  signout: (
    <>
      <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
      <path d="m16 17 5-5-5-5" />
      <path d="M21 12H9" />
    </>
  ),
  // A light bulb.
  idea: (
    <>
      <path d="M9 18h6" />
      <path d="M10 22h4" />
      <path d="M15.1 14c.2-1 .7-1.7 1.4-2.5A4.7 4.7 0 0 0 18 8a6 6 0 0 0-12 0c0 1 .2 2.2 1.5 3.5.7.8 1.2 1.5 1.4 2.5" />
    </>
  ),
  // A pencil.
  edit: (
    <>
      <path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" />
      <path d="m15 5 4 4" />
    </>
  ),
  check: <path d="M20 6 9 17l-5-5" />,
  // A chevron pointing right: "this opens".
  open: <path d="m9 6 6 6-6 6" />,
};

export function Glyph({ name }: { name: GlyphName }) {
  return (
    <svg className="glyph-svg" viewBox="0 0 24 24" width="1em" height="1em" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  );
}

/** A `button.link` that is a glyph: `label` is what a screen reader says and
 *  what hovering shows unless `title` says more. */
export function GlyphButton({ glyph, label, title, className, onClick, disabled }: {
  glyph: GlyphName;
  label: string;
  title?: string;
  className?: string;
  onClick?: () => void;
  disabled?: boolean;
}) {
  return (
    <button type="button" className={`link glyph ${className ?? ""}`.trim()} title={title ?? label} aria-label={label} onClick={onClick} disabled={disabled}>
      <Glyph name={glyph} />
    </button>
  );
}
