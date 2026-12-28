import { describe, expect, it } from "vitest";
import { correctionsText, readTerminology, termsText } from "./terminology";

describe("terminology", () => {
  it("reads one to a line, and leaves out what is not one", () => {
    expect(readTerminology("Zorg\n\n Globex ", "Sorg = Zorg\nnot one\n= Acme\nacne =")).toEqual({
      terms: ["Zorg", "Globex"], corrections: { sorg: "Zorg" },
    });
  });

  it("keeps an equals sign in the right word", () => {
    expect(readTerminology("", "a = b = c").corrections).toEqual({ a: "b = c" });
  });

  it("comes back the same", () => {
    const all = { terms: ["Zorg", "Acme"], corrections: { sorg: "Zorg", acne: "Acme" } };
    expect(readTerminology(termsText(all), correctionsText(all))).toEqual(all);
  });
});
