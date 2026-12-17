import { describe, expect, it } from "vitest";

import { agencyLetter, fillLetter, sharedValues, statesOf, stateText } from "./letter";

const VALUES = {
  "law name": "Massachusetts Public Records Law",
  "short name": "MPRL",
  days: "10",
  waiver: "",
  "agency name": "Boston Police Department",
  name: "John Doe",
  closing: "Sincerely,\n\nJohn Doe",
};

const TEMPLATE = "Dear { agency name }:\n\nUnder the { law name }, please send:\n\n{ requested docs }\n\n{ closing }";

const kinds = (parts) => parts.map(({ kind, text }) => [kind, text]);
const join = (parts) => parts.map(({ text }) => text).join("");

describe("fillLetter", () => {
  it("fills each placeholder and puts the requester's text in", () => {
    const parts = fillLetter(TEMPLATE, "Emails about parking", VALUES);
    expect(join(parts)).toBe(
      "Dear Boston Police Department:\n\nUnder the Massachusetts Public Records Law, please send:\n\n" +
        "Emails about parking\n\nSincerely,\n\nJohn Doe",
    );
    expect(kinds(parts)).toEqual([
      ["text", "Dear "],
      ["value", "Boston Police Department"],
      ["text", ":\n\nUnder the "],
      ["value", "Massachusetts Public Records Law"],
      ["text", ", please send:\n\n"],
      ["docs", "Emails about parking"],
      ["text", "\n\n"],
      ["value", "Sincerely,\n\nJohn Doe"],
    ]);
  });

  it("fills only the placeholders in the requester's text that the server fills after it", () => {
    const parts = fillLetter("{ requested docs }", "{ law name } records from { agency name }", VALUES);
    expect(kinds(parts)).toEqual([
      ["docs", "{ law name } records from "],
      ["value", "Boston Police Department"],
    ]);
  });

  it("leaves placeholders without a value to be filled when the request is filed", () => {
    const parts = fillLetter(TEMPLATE, "Emails", { ...VALUES, name: undefined, closing: undefined });
    expect(parts.at(-1)).toEqual({ kind: "tag", text: "{ closing }", tag: "closing" });
    expect(join(parts)).toContain("Emails\n\n{ closing }");
  });

  it("keeps a place for the requester's text before they write it", () => {
    const parts = fillLetter("Please send:\n\n{ requested docs }", "", {});
    expect(kinds(parts)).toEqual([
      ["text", "Please send:\n\n"],
      ["docs", ""],
    ]);
  });

  it("fills an edited letter, which is all the requester's", () => {
    const text = "To { agency name }: send { short name } records";
    expect(join(fillLetter(text, text, VALUES))).toBe("To Boston Police Department: send MPRL records");
  });
});

describe("letters by state", () => {
  const STATE = { id: 1, jurisdiction: "Massachusetts", text: "Dear { agency name }:\n\n{ requested docs }\n\n{ closing }" };
  const CITY = { id: 2, jurisdiction: "Boston", text: "Boston: { requested docs }" };
  const agency = (id, name, state, extra = {}) => ({
    id,
    name,
    state,
    template: 1,
    values: { "agency name": name, closing: "Thanks" },
    no_proxy_values: null,
    ...extra,
  });
  const proxied = agency(3, "State Police", 10, {
    values: { "agency name": "State Police", closing: "Filed by a filer" },
    no_proxy_values: { closing: "Thanks" },
  });
  const language = {
    tags: [],
    templates: [STATE, CITY],
    states: [
      { id: 20, name: "Federal", template: 1 },
      { id: 10, name: "Massachusetts", template: 1 },
    ],
    agencies: [agency(1, "Boston Police", 10, { template: 2 }), agency(2, "FBI", 20), proxied],
  };
  const join = (parts) => parts.map(({ text }) => text).join("");

  it("groups the chosen agencies by state, in the order they were chosen", () => {
    expect(statesOf(language).map(({ state, agencies }) => [state.name, agencies.map(({ id }) => id)])).toEqual([
      ["Massachusetts", [1, 3]],
      ["Federal", [2]],
    ]);
  });

  it("shares only the values every agency in a state gets", () => {
    const [boston, , police] = language.agencies;
    expect(sharedValues([boston, police], false)).toEqual({});
    expect(sharedValues([boston, police], true)).toEqual({ closing: "Thanks" });
    expect(sharedValues([boston], false)).toEqual(boston.values);
  });

  it("starts a state's letter from its template, unless the requester wrote their own", () => {
    const [massachusetts] = language.states;
    expect(stateText(language, massachusetts, {})).toBe(STATE.text);
    expect(stateText(language, massachusetts, { 20: "Mine" })).toBe("Mine");
    expect(stateText(language, { ...massachusetts, template: null }, {})).toBeNull();
  });

  it("writes each agency's letter from its own template or its state's letter", () => {
    const [boston] = language.agencies;
    expect(join(agencyLetter(language, boston, "Emails"))).toBe("Boston: Emails");
    expect(join(agencyLetter(language, boston, "Emails", { letters: { 10: "Hi { agency name }: { requested docs }" } }))).toBe(
      "Hi Boston Police: Emails",
    );
    expect(join(agencyLetter(language, proxied, "Emails", { noProxy: true }))).toBe("Dear State Police:\n\nEmails\n\nThanks");
    expect(agencyLetter(language, { ...boston, template: null }, "Emails")).toBeNull();
  });
});
