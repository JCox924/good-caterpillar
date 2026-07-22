import { useState } from "react";
import type { EventRecord } from "@coralcam/shared";
import { Chip } from "./Chip";
import { clipUrl } from "../lib/api";
import { fmtDuration, fmtScore, fullStamp, relTime } from "../lib/format";

/**
 * Clip player + event detail. The <video> src points at the clip endpoint,
 * which 302-redirects to a fresh read SAS.
 *
 * Known wrinkle (Phase 2 note): existing clips were uploaded without a
 * video/mp4 content-type, so some browsers refuse inline playback and treat the
 * response as a download — the <video> fires `error`. When that happens we show
 * a clear fallback with an "Open clip" link. The real fix is device-side (set
 * the blob content-type on upload); it only affects new clips, so this view
 * degrades gracefully rather than pretending to play.
 */
export function Player({
  event,
  nowMs,
  onBack,
}: {
  event: EventRecord;
  nowMs: number;
  onBack: () => void;
}): JSX.Element {
  const [playbackFailed, setPlaybackFailed] = useState(false);
  const url = clipUrl(event);
  const hasClip = !!event.clipBlobName;

  return (
    <div className="player">
      <header className="topbar">
        <button className="backbtn" type="button" onClick={onBack} aria-label="Back to events">
          <span aria-hidden="true">‹</span> Events
        </button>
      </header>

      <div className="player__stage">
        {!hasClip ? (
          <div className="player__note">
            <p className="player__notetitle">No clip yet</p>
            <p>This event hasn't been finalized with a clip. Check back once the upload completes.</p>
          </div>
        ) : playbackFailed ? (
          <div className="player__note">
            <p className="player__notetitle">Can't play inline</p>
            <p>
              The clip couldn't play in the browser — older clips were stored without a video
              content-type. You can still open it directly:
            </p>
            <a className="btn btn--amber" href={url} target="_blank" rel="noopener noreferrer">
              Open clip
            </a>
          </div>
        ) : (
          <video
            className="player__video"
            src={url}
            controls
            autoPlay
            muted
            playsInline
            preload="metadata"
            onError={() => setPlaybackFailed(true)}
          />
        )}
      </div>

      <div className="player__detail">
        <p className="player__rel">{relTime(event.startTs, nowMs)}</p>
        <p className="player__stamp">{fullStamp(event.startTs)}</p>

        <div className="chips chips--lg">
          {event.labels.length > 0 ? (
            event.labels.map((l) => <Chip key={l} label={l} />)
          ) : (
            <span className="chip chip--other">motion</span>
          )}
        </div>

        <dl className="stats">
          <div className="stat">
            <dt>Peak score</dt>
            <dd>{fmtScore(event.maxScore)}</dd>
          </div>
          <div className="stat">
            <dt>Duration</dt>
            <dd>{fmtDuration(event.duration)}</dd>
          </div>
          <div className="stat">
            <dt>Device</dt>
            <dd>{event.deviceId}</dd>
          </div>
        </dl>

        {hasClip && !playbackFailed && (
          <a className="player__openlink" href={url} target="_blank" rel="noopener noreferrer">
            Open clip in new tab
          </a>
        )}
        {event.clipBlobName && <p className="player__blob">{event.clipBlobName}</p>}
      </div>
    </div>
  );
}
