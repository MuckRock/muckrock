import { describe, expect, it } from "vitest";

import { editableText, fillLetter, templateGroups, templateLabel } from "./letter";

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

describe("templateGroups", () => {
  it("groups agencies by the template they get, in the order they were chosen", () => {
    const standard = { id: 1, jurisdiction: null, text: "" };
    const state = { id: 2, jurisdiction: "Massachusetts", text: "" };
    const agency = (id, template) => ({ id, name: `Agency ${id}`, template, values: {} });
    const groups = templateGroups({
      tags: [],
      editable: 1,
      templates: [standard, state],
      agencies: [agency(1, 2), agency(2, 1), agency(3, 2), agency(4, null)],
    });
    expect(groups.map(({ template, agencies }) => [templateLabel(template), agencies.map(({ id }) => id)])).toEqual([
      ["Massachusetts template", [1, 3]],
      ["Standard template", [2]],
    ]);
  });
});

describe("editableText", () => {
  const language = (text) => ({
    tags: [],
    editable: 1,
    templates: [{ id: 1, jurisdiction: null, text }],
    agencies: [],
  });

  it("puts the requester's text into the template to edit", () => {
    expect(editableText(language("Hi,\n\n{ requested docs }\n\nBye"), "Emails")).toBe("Hi,\n\nEmails\n\nBye");
  });

  it("keeps the requester's text when the template has no place for it", () => {
    expect(editableText(language("Hi,"), "Emails")).toBe("Hi,\n\nEmails");
  });

  it("has nothing to edit without a template", () => {
    expect(editableText({ ...language(""), editable: null }, "Emails")).toBeNull();
  });
});
