"use client";

import { memo, useCallback, useEffect, useRef, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ButtonGroup from "@cloudscape-design/components/button-group";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Badge from "@cloudscape-design/components/badge";
import Header from "@cloudscape-design/components/header";
import PromptInput from "@cloudscape-design/components/prompt-input";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import {
  api, ApiError, type CoPilotBoardItem, type CoPilotKind, type CoPilotState,
  type CoPilotStatus,
} from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { boardView, errorMessage, statusLine } from "@/lib/copilot-board";
import { toast } from "@/lib/notify";
import { Status } from "@/components/common/status";

const POLL_MS = 3000;
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

type SaveKind = "follow_up" | "decision" | "note";
const SAVE_AS: Record<SaveKind, { text: string; said: string }> = {
  follow_up: { text: "Save as follow-up", said: "Saved as follow-up" },
  decision: { text: "Save as decision", said: "Saved as decision" },
  note: { text: "Save to my notes", said: "Saved to your notes" },
};
/** What fits a suggestion best comes first in its menu. */
const SAVE_ORDER: Record<CoPilotKind, SaveKind[]> = {
  clarifying_questions: ["follow_up", "decision", "note"],
  risks: ["decision", "follow_up", "note"],
  follow_ups: ["follow_up", "decision", "note"],
};
const HANDLED: Record<Exclude<CoPilotStatus, "open">, string> = {
  done: "Done", saved: "Saved", dismissed: "Dismissed",
};

/** One suggestion, and what can be done with it. */
function Suggestion({ item, onStatus, onSave }: {
  item: CoPilotBoardItem;
  onStatus: (status: CoPilotStatus) => void;
  onSave: (kind: SaveKind) => void;
}) {
  return (
    <li>
      <div>
        {item.text}
        {item.fresh && <>{" "}<Badge color="blue">New</Badge></>}
        {item.times_suggested > 1 && (
          <Box variant="small"> Raised {item.times_suggested} times</Box>
        )}
      </div>
      <ButtonGroup
        variant="icon"
        dropdownExpandToViewport
        ariaLabel={`Actions for: ${item.text}`}
        items={[
          {
            type: "icon-button", id: "done", iconName: "check",
            text: item.kind === "clarifying_questions" ? "Asked" : "Done",
          },
          { type: "icon-button", id: "dismissed", iconName: "close", text: "Dismiss" },
          {
            type: "menu-dropdown", id: "more", text: "Save or copy",
            items: [
              ...SAVE_ORDER[item.kind].map((k) => ({ id: k, text: SAVE_AS[k].text })),
              { id: "copy", text: "Copy" },
            ],
          },
        ]}
        onItemClick={({ detail }) => {
          if (detail.id === "done" || detail.id === "dismissed") onStatus(detail.id);
          else if (detail.id === "copy") {
            copyText(item.text).then(() => toast.success("Copied"),
              (e) => toast.error(`Copy failed: ${message(e)}`));
          } else onSave(detail.id as SaveKind);
        }}
      />
    </li>
  );
}

/** Who the Co-Pilot is and what kind of meeting this is. */
function useChoices() {
  const [modes, setModes] = useState<string[]>([]);
  const [types, setTypes] = useState<string[]>([]);
  const [mode, setMode] = useState("SA");
  const [type, setType] = useState("General");
  useEffect(() => {
    let live = true;
    Promise.all([api.getCopilotModes(), api.getCopilotMeetingTypes(), api.getSettings()])
      .then(([m, t, s]) => {
        if (!live) return;
        setModes(m.map((x) => x.name));
        setTypes(t.map((x) => x.name));
        if (s.live_copilot_mode) setMode(s.live_copilot_mode);
        if (s.live_copilot_meeting_type) setType(s.live_copilot_meeting_type);
      })
      .catch(() => { /* the lists offer what is chosen now */ });
    return () => { live = false; };
  }, []);

  const change = async (
    what: string, next: string, before: string,
    show: (v: string) => void, send: () => Promise<unknown>,
  ) => {
    if (next === before) return;
    show(next);
    try {
      await send();
      toast.success(`${what}: ${next}`);
    } catch (e) {
      show(before);
      toast.error(`${what} was not changed: ${message(e)}`);
    }
  };
  return {
    modes, types, mode, type,
    changeMode: (v: string) =>
      change("Co-Pilot role", v, mode, setMode, () => api.setCopilotActive(v, undefined)),
    changeType: (v: string) =>
      change("Meeting type", v, type, setType, () => api.setCopilotActive(undefined, v)),
  };
}

const options = (names: string[], current: string) =>
  [...new Set([current, ...names])].map((value) => ({ value, label: value }));

/**
 * What the Co-Pilot suggests during the call.
 *
 * It runs in the backend, whichever screen is open. This only reads its
 * board, which costs no model call: each suggestion once, with what the
 * user made of it. It is told about that, and does not raise it again.
 */
export const CoPilotPanel = memo(function CoPilotPanel() {
  const [state, setState] = useState<CoPilotState | null>(null);
  const [checking, setChecking] = useState(false);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const choices = useChoices();

  const waiting = useRef(false);
  const load = useCallback(async () => {
    if (waiting.current) return;
    waiting.current = true;
    const next = await api.copilotState().catch(() => null);
    waiting.current = false;
    if (next) setState(next); // Restarting otherwise. Keep what is shown.
  }, []);
  useEffect(() => {
    void Promise.resolve().then(load);
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  const check = async () => {
    setChecking(true);
    try {
      const r = await api.copilotTick();
      if (!r.error && !r.clarifying_questions.length && !r.risks.length && !r.follow_ups.length) {
        toast.message("Nothing new to add right now.");
      }
      await load();
    } catch (e) {
      // Turned off, or between two recordings.
      if (!(e instanceof ApiError && (e.status === 403 || e.status === 409))) {
        toast.error(`The Co-Pilot could not check: ${message(e)}`);
      }
    } finally {
      setChecking(false);
    }
  };

  const paused = !!state?.paused;
  const pause = async () => {
    try {
      await api.copilotPause(!paused);
      await load();
    } catch (e) {
      toast.error(`The Co-Pilot did not ${paused ? "resume" : "pause"}: ${message(e)}`);
    }
  };

  const setStatus = async (item: CoPilotBoardItem, status: CoPilotStatus) => {
    setState((s) => s && {
      ...s,
      board: s.board.map((i) => (i.id === item.id ? { ...i, status, fresh: false } : i)),
    });
    try {
      await api.copilotSetItem(item.id, status);
    } catch (e) {
      toast.error(`Not updated: ${message(e)}`);
      void load();
    }
  };
  const save = async (item: CoPilotBoardItem, kind: SaveKind) => {
    try {
      await api.saveCopilotSuggestion(kind, item.text);
      toast.success(SAVE_AS[kind].said);
      await setStatus(item, "saved");
    } catch (e) {
      toast.error(`Not saved: ${message(e)}`);
    }
  };
  const ask = async () => {
    const q = question.trim();
    if (!q || asking) return;
    setAsking(true);
    try {
      await api.copilotAsk(q);
      setQuestion("");
      await load();
    } catch (e) {
      toast.error(`The Co-Pilot didn't answer: ${message(e)}`);
    } finally {
      setAsking(false);
    }
  };

  const view = boardView(state?.board ?? []);
  const error = errorMessage(state?.error);
  const answers = [...(state?.qa ?? [])].reverse().slice(0, 3);
  return (
    <Container
      fitHeight
      header={(
        <Header
          variant="h2"
          counter={view.openCount ? `(${view.openCount})` : undefined}
          description={statusLine(state) || "Starting"}
          actions={(
            <SpaceBetween direction="horizontal" size="xs">
              <Button
                iconName="refresh"
                ariaLabel="Check the conversation now"
                loading={checking}
                disabled={paused}
                onClick={() => void check()}
              />
              <Button
                iconName={paused ? "play" : "pause"}
                ariaLabel={paused ? "Resume the Co-Pilot" : "Pause the Co-Pilot"}
                onClick={() => void pause()}
              />
            </SpaceBetween>
          )}
        >
          Co-Pilot
        </Header>
      )}
      footer={(
        <SpaceBetween direction="horizontal" size="xs">
          <Select
            ariaLabel="Co-Pilot role"
            expandToViewport
            selectedOption={{ value: choices.mode, label: choices.mode }}
            options={options(choices.modes, choices.mode)}
            onChange={({ detail }) => void choices.changeMode(detail.selectedOption.value ?? choices.mode)}
          />
          <Select
            ariaLabel="Meeting type"
            expandToViewport
            selectedOption={{ value: choices.type, label: choices.type }}
            options={options(choices.types, choices.type)}
            onChange={({ detail }) => void choices.changeType(detail.selectedOption.value ?? choices.type)}
          />
        </SpaceBetween>
      )}
    >
      <div className="call-scroll" role="region" aria-label="Co-Pilot suggestions" tabIndex={0}>
        <SpaceBetween size="m">
          {error && <Status type="warning">{error}</Status>}
          <PromptInput
            value={question}
            onChange={({ detail }) => setQuestion(detail.value)}
            onAction={() => void ask()}
            ariaLabel="Ask the Co-Pilot about this call"
            placeholder="Ask about this call"
            actionButtonIconName="send"
            actionButtonAriaLabel="Ask"
            disableActionButton={asking || !question.trim()}
            nativeTextareaAttributes={{ maxLength: 1000 }}
          />
          {asking && <Status type="loading">Reading the call</Status>}
          {answers.map((x) => (
            <div key={x.asked_at + x.question}>
              <Box fontWeight="bold">{x.question}</Box>
              <div className="pre-wrap">{x.answer}</div>
            </div>
          ))}
          {view.open.map((group) => (
            <div key={group.kind}>
              <Box variant="h3">{group.title}</Box>
              <ul className="board">
                {group.items.map((item) => (
                  <Suggestion
                    key={item.id}
                    item={item}
                    onStatus={(s) => void setStatus(item, s)}
                    onSave={(k) => void save(item, k)}
                  />
                ))}
              </ul>
            </div>
          ))}
          {!view.openCount && (
            <Box color="text-body-secondary">
              {state?.last_tick_at
                ? "Nothing to act on. New suggestions show here as the conversation moves on."
                : "Listening. The first suggestions come after the first update."}
            </Box>
          )}
          {view.handled.length > 0 && (
            <ExpandableSection headerText={`Handled (${view.handled.length})`}>
              <ul className="board">
                {view.handled.map((item) => (
                  <li key={item.id}>
                    <div>
                      <Box color="text-body-secondary">
                        {item.status !== "open" && `${HANDLED[item.status]}: `}{item.text}
                      </Box>
                    </div>
                    <Button
                      variant="icon"
                      iconName="undo"
                      ariaLabel={`Put back: ${item.text}`}
                      onClick={() => void setStatus(item, "open")}
                    />
                  </li>
                ))}
              </ul>
            </ExpandableSection>
          )}
        </SpaceBetween>
      </div>
    </Container>
  );
});
