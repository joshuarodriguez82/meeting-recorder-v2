# MCP tool spec: Meeting Recorder

The names and rules of the tools in `mcp-server/`. The recorder's server
is meant to be used beside others in one assistant, the AI Context Hub's
among them, so its names have to be clear on their own. A naming document
with nothing enforcing it drifts, so a test holds the code to this one.

---

## 1. Vocabulary

| Concept | Name | Notes |
| --- | --- | --- |
| the company | `client` | It is persisted across session JSONs, the REST API, the register, the exports and the UI. |
| the engagement | `project` | Belongs to one client. "Phase 1" of two clients is two projects. |
| a recorded meeting | `meeting` | Was `session`; renamed because "session" also means a Claude Code session, and an ambiguous tool name is one a model gets right only sometimes. |

## 2. Joining with the AI Context Hub

`get_context_hub_binding(client, project=None)` gives the `workspaceId`
and `projectId` a client's meetings are sent to. Look things up in the hub
by those, not by a name: names are neither unique nor stable. No token is
in any answer, only whether there is one on this machine.

## 3. Tool naming

`verb_noun`, no exceptions.

| Tool | Carries identifiers? |
| --- | --- |
| `search_meetings` | per-hit, where the hit is a meeting |
| `ask_knowledge_base` | in cited sources |
| `list_open_commitments` | yes — exact |
| `list_clients` | client names |
| `list_meetings` | yes — exact |
| `get_meeting` | yes — exact |
| `get_context_hub_binding` | yes — returns AI Context Hub `workspaceId` and `projectId` for a scope |

The identifier *parameter* remains `session_id`, not `meeting_id`: it is
the key in `/sessions/{id}`, in every stored session JSON, and in the
exports. The tool name removes the model-facing ambiguity; renaming the
field would ripple through the backend and buy nothing further. So the
surface reads `get_meeting(session_id=…)` — mildly awkward, deliberate.

## 4. Reaching the backend

The Tauri shell writes the live
port to `<data_root>/backend-port` beside `extension-token`, because
`pick_free_port()` falls back to an ephemeral port when 17645 is taken
and the IPC that knows it only serves the webview. Precedence:
`MEETING_RECORDER_URL` > `MEETING_RECORDER_PORT` > the port file >
17645. An explicit override outranks the file so a tunnel is never
overruled by a stale local write.

## 5. Read-only

Every tool is annotated read-only. Write tools are
legitimate and probably wanted later, but ship separately, named
clearly, and annotated as non-read-only — the moment one tool in a set
can write, cautious users treat the whole set as dangerous.

## 6. Errors

The output goes to a language model, so an error is text the model
reasons about.

```
MEETING RECORDER ERROR — the app isn't running. Start Meeting Recorder and try again.
```

Prefix, plain cause, the action that fixes it. And the rule this
codebase has re-learned most often:

> **An empty result must say it is empty**, and must be distinguishable
> from a failure to read. "No open commitments for Globex" and a blank
> response look identical to a model, and one of them makes it invent an
> answer.

## 7. Enforcement

`mcp-server/tests/test_tool_spec.py` reads this file and asserts that the
registered tool names match §3 exactly, no extras and none missing. It
runs in `pr-checks`, so a mismatch blocks a merge.
