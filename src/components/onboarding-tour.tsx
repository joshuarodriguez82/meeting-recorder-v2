"use client";

import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import LiveRegion from "@cloudscape-design/components/live-region";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { markTourSeen, TOUR } from "@/lib/tour";
import { GuideText, type OpenPage } from "@/components/common/guide-text";

/**
 * What to set up first, step by step. It opens by itself once, when no
 * AI service is set up and nothing was recorded yet, and again from the
 * Usage Guide. It explains and leads to the page where a step is done;
 * nothing is set in here.
 */
export function OnboardingTour({ onClose, onPage }: { onClose: () => void; onPage: OpenPage }) {
  const [at, setAt] = useState(0);
  const step = TOUR[at];
  const last = at === TOUR.length - 1;

  const finish = () => {
    markTourSeen();
    onClose();
  };
  const go: OpenPage = (page, tab) => {
    finish();
    onPage(page, tab);
  };
  const { go: there } = step;

  return (
    <Modal
      visible
      header={step.title}
      onDismiss={({ detail }) => {
        // A press beside it is easily made, and it would not come back.
        if (detail.reason !== "overlay") finish();
      }}
      footer={(
        <div className="tour-buttons">
          <Button variant="link" onClick={finish}>{last ? "Close" : "Skip the tour"}</Button>
          <SpaceBetween direction="horizontal" size="xs">
            {at > 0 && <Button onClick={() => setAt(at - 1)}>Back</Button>}
            {there && <Button onClick={() => go(there.page, there.tab)}>{there.label}</Button>}
            <Button variant="primary" onClick={() => (last ? finish() : setAt(at + 1))}>
              {last ? "Done" : "Next"}
            </Button>
          </SpaceBetween>
        </div>
      )}
    >
      <SpaceBetween size="s">
        <LiveRegion>
          <Box color="text-body-secondary">Step {at + 1} of {TOUR.length}
            <span className="read-only">: {step.title}</span>
          </Box>
        </LiveRegion>
        <GuideText text={step.text} onPage={go} />
      </SpaceBetween>
    </Modal>
  );
}
