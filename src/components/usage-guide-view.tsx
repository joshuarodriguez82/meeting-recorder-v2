"use client";

import { useEffect, useRef, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import SideNavigation from "@cloudscape-design/components/side-navigation";
import SpaceBetween from "@cloudscape-design/components/space-between";
import TextFilter from "@cloudscape-design/components/text-filter";
import { BRIEFING_PROMPT } from "@/lib/briefing-prompt";
import { findTopics, GUIDE_TOPICS } from "@/lib/guide";
import { navView } from "@/lib/nav";
import { CopyButton } from "@/components/common/copy-button";
import { GuideText, type OpenPage } from "@/components/common/guide-text";

/** How to use the app: the topics on the left, one of them on the right. */
export function UsageGuideView({ onLaunchSetup, onPage }: {
  onLaunchSetup: () => void;
  onPage: OpenPage;
}) {
  const [id, setId] = useState(GUIDE_TOPICS[0].id);
  const [words, setWords] = useState("");
  const groups = findTopics(words);
  const found = groups.reduce((n, g) => n + g.topics.length, 0);
  const topic = GUIDE_TOPICS.find((t) => t.id === id) ?? GUIDE_TOPICS[0];

  // A link in one topic leads to the start of the other, for the
  // keyboard and a screen reader too.
  const page = useRef<HTMLDivElement>(null);
  const shown = useRef(id);
  useEffect(() => {
    if (shown.current === id) return;
    shown.current = id;
    window.scrollTo(0, 0);
    page.current?.focus({ preventScroll: true });
  }, [id]);

  return (
    <SpaceBetween size="m">
      <Header
        variant="h1"
        description={navView("help")?.description}
        actions={<Button onClick={onLaunchSetup}>Show the setup tour</Button>}
      >
        Usage Guide
      </Header>
      <div className="guide">
        <SpaceBetween size="s">
          <TextFilter
            filteringText={words}
            filteringPlaceholder="Find in the guide"
            filteringAriaLabel="Find in the guide"
            countText={`${found} ${found === 1 ? "topic" : "topics"}`}
            onChange={({ detail }) => setWords(detail.filteringText)}
          />
          <h2 className="read-only">Topics</h2>
          {found ? (
            <SideNavigation
              activeHref={`#${topic.id}`}
              items={groups.map((g) => ({
                type: "section-group" as const,
                title: g.title,
                items: g.topics.map((t) => ({ type: "link" as const, text: t.title, href: `#${t.id}` })),
              }))}
              onFollow={(e) => {
                e.preventDefault();
                setId(e.detail.href.slice(1));
              }}
            />
          ) : (
            <Box color="text-body-secondary">No topic has these words.</Box>
          )}
        </SpaceBetween>
        <div ref={page} tabIndex={-1} className="no-outline" role="region" aria-label={topic.title}>
          <Container header={<Header variant="h2">{topic.title}</Header>}>
            <SpaceBetween size="m">
              <GuideText text={topic.text} onPage={onPage} onTopic={setId} />
              {topic.id === "extension" && (
                <ExpandableSection
                  headerText="The prompt for Microsoft 365 Copilot"
                  headerActions={<CopyButton text={BRIEFING_PROMPT} label="Copy the prompt" />}
                >
                  <div className="prompt">{BRIEFING_PROMPT}</div>
                </ExpandableSection>
              )}
            </SpaceBetween>
          </Container>
        </div>
      </div>
    </SpaceBetween>
  );
}
