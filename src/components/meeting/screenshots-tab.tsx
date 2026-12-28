import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import Modal from "@cloudscape-design/components/modal";
import Pagination from "@cloudscape-design/components/pagination";
import SpaceBetween from "@cloudscape-design/components/space-between";
import type { SessionFull } from "@/lib/api";
import { clock } from "@/lib/elapsed";
import { useMediaUrl } from "@/lib/use-media-url";

export function ScreenshotsTab({ meeting }: { meeting: SessionFull }) {
  const shots = meeting.screenshots ?? [];
  const mediaUrl = useMediaUrl();
  const [zoomed, setZoomed] = useState<number | null>(null);
  const picture = (i: number, alt: string) => mediaUrl && (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={mediaUrl(`/sessions/${meeting.session_id}/screenshots/${i}`)} alt={alt} loading="lazy" />
  );
  const thumb = (i: number, alt: string) => (
    <button type="button" className="thumb" title="Enlarge" onClick={() => setZoomed(i)}>
      {picture(i, alt)}
    </button>
  );

  // Slides from an imported video come with what was said about them.
  // Screenshots taken while recording have only the picture.
  const slides = (meeting.slide_notes ?? []).filter((n) => shots.includes(n.path));
  const noted = new Set(slides.map((n) => n.path));
  const plain = shots.map((_, i) => i).filter((i) => !noted.has(shots[i]));

  return (
    <SpaceBetween size="l">
      {slides.length > 0 && (
        <SpaceBetween size="m">
          <Box color="text-body-secondary">
            Slides from the recording, each with what was said while it was
            on screen. Written by AI from the transcript, and exported with
            the meeting&apos;s other files.
          </Box>
          {slides.map((n) => (
            <SpaceBetween key={n.path} size="xs">
              {thumb(shots.indexOf(n.path), `Slide ${n.slide}`)}
              <Box variant="h4">
                Slide {n.slide}, {clock(n.time_s)}{n.title && `: ${n.title}`}
              </Box>
              {n.summary
                ? <Box>{n.summary}</Box>
                : !n.discussed && <Box color="text-body-secondary">Shown without discussion.</Box>}
              {([["Points", n.points], ["Questions raised", n.questions],
                ["Actions", n.actions]] as const).map(([label, items]) => items.length > 0 && (
                <div key={label}>
                  <Box variant="awsui-key-label">{label}</Box>
                  <ul className="plain-list">{items.map((x, k) => <li key={k}>{x}</li>)}</ul>
                </div>
              ))}
            </SpaceBetween>
          ))}
        </SpaceBetween>
      )}
      {plain.length > 0 && (
        <SpaceBetween size="s">
          <Box color="text-body-secondary">
            Taken during the meeting. The AI sees them when it writes the summary.
          </Box>
          <div className="thumbs">
            {plain.map((i) => <div key={i}>{thumb(i, `Screenshot ${i + 1}`)}</div>)}
          </div>
        </SpaceBetween>
      )}
      <Modal
        visible={zoomed !== null}
        onDismiss={() => setZoomed(null)}
        size="max"
        header={zoomed === null ? "" : `Screenshot ${zoomed + 1} of ${shots.length}`}
        footer={shots.length > 1 && zoomed !== null && (
          <Pagination
            currentPageIndex={zoomed + 1}
            pagesCount={shots.length}
            onChange={({ detail }) => setZoomed(detail.currentPageIndex - 1)}
          />
        )}
      >
        <div className="zoomed">
          {zoomed !== null && picture(zoomed, `Screenshot ${zoomed + 1}`)}
        </div>
      </Modal>
    </SpaceBetween>
  );
}
