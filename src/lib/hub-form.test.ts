import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { hubFormChanged, reasonOf } from "./hub-form";

describe("reasonOf", () => {
  it("shows what the backend says went wrong", () => {
    const detail = "The hub rejected the personal access token";
    expect(reasonOf(new ApiError(`Bad Request: ${detail}`, 400, {
      type: "about:blank", title: "Bad Request", status: 400, detail,
    } as never))).toBe(detail);
    expect(reasonOf(new Error(`400: {"detail": "${detail}"}`))).toBe(detail);
  });
  it("shows anything else as it came", () => {
    expect(reasonOf(new TypeError("Failed to fetch"))).toBe("Failed to fetch");
    expect(reasonOf(new Error("400: {not json}"))).toBe("400: {not json}");
    expect(reasonOf("offline")).toBe("offline");
  });
});

describe("hubFormChanged", () => {
  const conn = {
    connected: true, hub_url: "https://hub.example.com", workspace_id: "w1",
  } as never;
  const empty = { hubUrl: "", token: "", workspaceId: "" };

  it("is unchanged as loaded, however the address is written", () => {
    for (const hubUrl of ["https://hub.example.com", "https://hub.example.com/",
      " https://hub.example.com/mcp "]) {
      expect(hubFormChanged({ hubUrl, token: "", workspaceId: "w1" }, conn)).toBe(false);
    }
    expect(hubFormChanged(empty, null)).toBe(false);
    expect(hubFormChanged(empty, { connected: false } as never)).toBe(false);
  });
  it("is changed by each field", () => {
    const same = { hubUrl: "https://hub.example.com", token: "", workspaceId: "w1" };
    expect(hubFormChanged({ ...same, token: "t" }, conn)).toBe(true);
    expect(hubFormChanged({ ...same, workspaceId: "" }, conn)).toBe(true);
    expect(hubFormChanged({ ...same, hubUrl: "https://other.example" }, conn)).toBe(true);
    expect(hubFormChanged(same, { connected: false } as never)).toBe(true);
  });
});
