import { describe, expect, it } from "vitest";

import { parseMarkdown, serializeMarkdown } from "./markdown";

const roundTrip = (text, profile) => serializeMarkdown(parseMarkdown(text, profile), profile);

describe("markdown profile", () => {
  it.each([
    "Plain sentence.",
    "Line one\nLine two",
    "First paragraph.\n\nSecond paragraph.",
    "- one\n- two\n- three",
    "* one\n* two",
    "Intro:\n- one\n- two",
    "1. one\n2. two",
    "1) one\n2) two",
    "- one\n  - nested\n- two",
    "**bold** and *em* and [a link](https://example.com)",
    "# Heading\n\nBody",
    "> quoted",
    "Costs 5 * 3 dollars",
    "Check [x] the box",
    "snake_case_name",
    "<b>raw</b> html",
    '<div class="note">\nblock html\n</div>',
    "Section 552(b)(c)",
  ])("keeps %j as written", (text) => {
    expect(roundTrip(text)).toBe(text);
  });

  it("escapes a typed asterisk pair that would become emphasis", () => {
    const doc = parseMarkdown("placeholder");
    const text = doc.type.schema.text("*not em*");
    const edited = doc.type.create(null, doc.type.schema.nodes.paragraph.create(null, text));
    expect(serializeMarkdown(edited)).toBe("\\*not em\\*");
    expect(parseMarkdown(serializeMarkdown(edited)).textContent).toBe("*not em*");
  });

  it("escapes a dash typed at the start of a line after a line break", () => {
    const { schema } = parseMarkdown("").type;
    const paragraph = schema.nodes.paragraph.create(null, [
      schema.text("a"),
      schema.nodes.hard_break.create(),
      schema.text("- b"),
    ]);
    const out = serializeMarkdown(schema.nodes.doc.create(null, paragraph));
    expect(out).toBe("a\n\\- b");
    expect(parseMarkdown(out).childCount).toBe(1);
  });

  it("escapes literal HTML typed as text", () => {
    const { schema } = parseMarkdown("").type;
    const paragraph = schema.nodes.paragraph.create(null, schema.text("<b>x</b> &amp;"));
    const out = serializeMarkdown(schema.nodes.doc.create(null, paragraph));
    expect(parseMarkdown(out).textContent).toBe("<b>x</b> &amp;");
  });

  it("writes new bullet lists with dashes", () => {
    const { schema } = parseMarkdown("").type;
    const item = (t) => schema.nodes.list_item.create(null, schema.nodes.paragraph.create(null, schema.text(t)));
    const list = schema.nodes.bullet_list.create(null, [item("a"), item("b")]);
    expect(serializeMarkdown(schema.nodes.doc.create(null, list))).toBe("- a\n- b");
  });
});

describe("plain profile", () => {
  it.each([
    "Dear officer,\nPlease send *all* records about [x] since 2020-01-01.",
    "Records under 5 U.S.C. § 552(b)(c) & <related> items_here",
    "# not a heading\n> not a quote\n`not code`",
    "Please provide:\n- emails\n- memos\n\nThank you.",
    "1. first\n2. second",
  ])("keeps %j exactly", (text) => {
    expect(roundTrip(text, "plain")).toBe(text);
  });

  it("reads only lists as structure", () => {
    const doc = parseMarkdown("# Title\n\n- a\n- b", "plain");
    expect(doc.child(0).type.name).toBe("paragraph");
    expect(doc.child(1).type.name).toBe("bullet_list");
  });
});

describe("template placeholders", () => {
  it("reads each placeholder as one node and writes it back as typed", () => {
    const text = "Pursuant to the { law name } ({ short name }):\n\n{ requested docs }\n\n{ closing }";
    const doc = parseMarkdown(text, "plain");
    const tags = [];
    doc.descendants((node) => {
      if (node.type.name === "template_tag") tags.push(node.attrs.name);
    });
    expect(tags).toEqual(["law name", "short name", "requested docs", "closing"]);
    expect(serializeMarkdown(doc, "plain")).toBe(text);
  });

  it("leaves unknown or misspaced braces as text", () => {
    const doc = parseMarkdown("{ lawname } {law name} { requested  docs }", "plain");
    expect(doc.firstChild.childCount).toBe(1);
    expect(doc.textContent).toBe("{ lawname } {law name} { requested  docs }");
  });

  it("are plain text in Markdown fields", () => {
    expect(parseMarkdown("{ law name }").firstChild.firstChild.isText).toBe(true);
  });
});
