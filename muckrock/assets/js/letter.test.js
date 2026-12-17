import { describe, expect, it } from "vitest";

import { fillLetter, groupsOf, groupTemplate, groupText, tabsOf } from "./letter";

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

describe("letters by group", () => {
  const STATE = { id: 1, jurisdiction: "Massachusetts", text: "Dear { agency name }:\n\n{ requested docs }\n\n{ closing }" };
  const CITY = { id: 2, jurisdiction: "Boston", text: "Boston: { requested docs }" };
  const agency = (id, name, group, extra = {}) => ({
    id,
    name,
    group,
    template: 1,
    values: { "agency name": name, closing: "Thanks" },
    no_proxy_values: null,
    ...extra,
  });
  const proxied = agency(3, "State Police", 10, {
    values: { "agency name": "State Police", closing: "Filed by a filer" },
    no_proxy_values: { closing: "Thanks" },
  });
  const boston = { id: 30, name: "Boston, MA", local: true, template: 2 };
  const language = {
    tags: [],
    templates: [STATE, CITY],
    groups: [
      { id: 20, name: "Federal", local: false, template: 1 },
      { id: 10, name: "Massachusetts", local: false, template: 1 },
      boston,
    ],
    agencies: [agency(1, "Boston Police", 30, { template: 2 }), agency(2, "FBI", 20), proxied],
  };

  it("puts the states first, then the localities, each in the order they were chosen", () => {
    expect(groupsOf(language).map(({ group, agencies }) => [group.name, agencies.map(({ id }) => id)])).toEqual([
      ["Federal", [2]],
      ["Massachusetts", [3]],
      ["Boston, MA", [1]],
    ]);
  });

  it("writes each group's letter in its template language", () => {
    const [federal] = language.groups;
    expect(groupTemplate(language, federal)).toBe(STATE.text);
    expect(groupTemplate(language, boston)).toBe(CITY.text);
    expect(groupTemplate(language, { ...federal, template: null })).toBeNull();
  });

  it("uses the requester's version of a group's letter in place of its template language", () => {
    const letters = { jurisdictions: { 30: "Mine" } };
    expect(groupText(language, boston, letters)).toBe("Mine");
    expect(groupText(language, language.groups[1], letters)).toBe(STATE.text);
  });

  it("gives each agency with its own letter a tab after the groups, dropping groups left empty", () => {
    const tabs = tabsOf(language, new Set([3, 1]));
    expect(tabs.map(({ key, agencies, custom }) => [key, agencies.map(({ id }) => id), custom])).toEqual([
      ["group-20", [2], false],
      ["agency-1", [1], true],
      ["agency-3", [3], true],
    ]);
    expect(tabs[2].group.name).toBe("Massachusetts");
  });
});
