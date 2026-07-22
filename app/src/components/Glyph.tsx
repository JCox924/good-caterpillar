/**
 * The CoralCam mark: a watching lens — amber aperture ring around a coral
 * pupil. Echoes the app/launcher icon. Sizes via the `size` prop; inherits
 * currentColor nowhere (uses fixed brand hues) so it reads on any surface.
 */
export function Glyph({ size = 24, live = false }: { size?: number; live?: boolean }): JSX.Element {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 100 100"
      fill="none"
      role="img"
      aria-label="CoralCam"
      className={live ? "glyph glyph--live" : "glyph"}
    >
      <circle cx="50" cy="50" r="34" stroke="var(--amber)" strokeWidth="7" />
      <circle cx="50" cy="50" r="20.5" stroke="var(--line-strong)" strokeWidth="1.5" />
      <circle cx="50" cy="50" r="12" fill="var(--coral)" />
    </svg>
  );
}
