import { useState } from "react";
import type { EventRecord } from "@coralcam/shared";
import { Glyph } from "./Glyph";

/**
 * Event thumbnail. The device isn't posting thumbnails yet, so most events have
 * no thumbnailRef — we fall back to the brand-mark placeholder rather than
 * breaking. When a ref is present and looks fetchable (data URI or URL), it's
 * shown as an <img>; a load error also falls back to the placeholder.
 */
export function Thumbnail({ event }: { event: EventRecord }): JSX.Element {
  const [failed, setFailed] = useState(false);
  const ref = event.thumbnailRef;
  const fetchable = !!ref && (/^(data:|https?:|\/)/.test(ref));

  if (fetchable && !failed) {
    return (
      <div className="thumb">
        <img src={ref} alt="" loading="lazy" onError={() => setFailed(true)} />
      </div>
    );
  }
  return (
    <div className="thumb thumb--empty" aria-hidden="true">
      <Glyph size={22} />
    </div>
  );
}