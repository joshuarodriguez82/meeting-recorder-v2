"use client";

import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useMediaUrl } from "@/lib/use-media-url";
import { CopyButton } from "@/components/common/copy-button";
import type { Screen, Screenshots, Shot } from "./use-screenshots";

const time = (at: number) =>
  new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

/** A picture, or a word in its place: one that was taken must never look
 *  like one that was not. */
function Picture({ shot }: { shot: Shot }) {
  const mediaUrl = useMediaUrl();
  const [failed, setFailed] = useState(false);
  const name = `Screenshot ${shot.index + 1}`;
  if (failed) {
    return <Box textAlign="center" padding="s">{name} is attached, but can&apos;t be shown now</Box>;
  }
  return mediaUrl && (
    // From the recording in progress: the meeting's own file is written
    // when it stops.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={mediaUrl(`/recording/screenshots/${shot.index}`)}
      alt={name}
      onError={() => setFailed(true)}
    />
  );
}

/** What was taken during this recording, and where it goes. */
export function ShotsPanel({ shots, folder }: Pick<Screenshots, "shots" | "folder">) {
  const [zoomed, setZoomed] = useState<Shot | null>(null);
  return (
    <Container
      header={(
        <Header variant="h2" counter={shots.length ? `(${shots.length})` : undefined}>
          Screenshots
        </Header>
      )}
    >
      <SpaceBetween size="s">
        {shots.length > 0 ? (
          <div className="strip">
            {shots.map((s) => (
              <button
                key={s.index}
                type="button"
                className="thumb"
                title={`Screenshot ${s.index + 1}, ${time(s.takenAt)}`}
                onClick={() => setZoomed(s)}
              >
                <Picture shot={s} />
              </button>
            ))}
          </div>
        ) : <Box color="text-body-secondary">None yet. The AI sees them when it writes the summary.</Box>}
        {folder && (
          <Box variant="small">
            Saved in <code className="path">{folder}</code>{" "}
            <CopyButton icon text={folder} label="Copy the folder's path" />
          </Box>
        )}
      </SpaceBetween>
      <Modal
        visible={!!zoomed}
        onDismiss={() => setZoomed(null)}
        size="max"
        header={zoomed ? `Screenshot ${zoomed.index + 1}, taken at ${time(zoomed.takenAt)}` : ""}
      >
        <div className="zoomed">{zoomed && <Picture key={zoomed.index} shot={zoomed} />}</div>
      </Modal>
    </Container>
  );
}

function where(s: Screen): string {
  if (!s.x && !s.y) return "main display";
  if (s.x) return `${s.x > 0 ? "right" : "left"} of the main one`;
  return `${s.y > 0 ? "below" : "above"} the main one`;
}

/** Asked when there is more than one display. */
export function ScreenChoice({ choice, capture, dismissChoice }: Pick<
  Screenshots, "choice" | "capture" | "dismissChoice">) {
  return (
    <Modal visible={!!choice} onDismiss={dismissChoice} header="Which display?">
      <SpaceBetween size="s">
        <Box>The picture is added to this meeting, and the AI sees it when it writes the summary.</Box>
        {choice?.screens.map((s, i) => (
          <Button key={i} fullWidth onClick={() => void capture(choice.dir, s)}>
            Display {i + 1}{s.name ? ` (${s.name})` : ""}: {Math.round(s.width)} × {Math.round(s.height)}, {where(s)}
          </Button>
        ))}
      </SpaceBetween>
    </Modal>
  );
}
