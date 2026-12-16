import MarkdownIt from "markdown-it";
import type Token from "markdown-it/lib/token.mjs";
import type { Node } from "prosemirror-model";
import {
  MarkdownParser,
  MarkdownSerializer,
  MarkdownSerializerState,
  defaultMarkdownParser,
  defaultMarkdownSerializer,
} from "prosemirror-markdown";

import { plainSchema, schema } from "./schema";
import { tagText, templateTagRule } from "./templateTags";

/**
 * How text in a field is read.
 *
 * - `markdown`: CommonMark, as the server's `commonmark` filter renders it.
 * - `plain`: request text sent as typed, where only lists, line breaks and
 *   template placeholders such as `{ law name }` are structure. Nothing is
 *   escaped, so the saved text is exactly what was typed.
 */
export type MarkdownProfile = "markdown" | "plain";

// Every block and inline rule except lists, paragraphs and line breaks
const PLAIN_TEXT_DISABLED_RULES = [
  "code",
  "fence",
  "blockquote",
  "hr",
  "heading",
  "lheading",
  "html_block",
  "reference",
  "html_inline",
  "backticks",
  "emphasis",
  "link",
  "image",
  "autolink",
  "entity",
  "escape",
];

function tokenizer(profile: MarkdownProfile): MarkdownIt {
  if (profile === "plain") {
    return MarkdownIt("commonmark", { html: false })
      .disable(PLAIN_TEXT_DISABLED_RULES)
      .use(templateTagRule);
  }
  return MarkdownIt("commonmark", { html: true });
}

/** Whether a list starts on the line right after the block before it. */
function isJoined(token: Token, tokens: Token[], i: number): boolean {
  for (let j = i - 1; j >= 0; j--) {
    const prev = tokens[j];
    if (prev.level === token.level && prev.nesting === 1 && prev.map) {
      return prev.map[1] === token.map?.[0];
    }
    if (prev.level < token.level) {
      return false;
    }
  }
  return false;
}

const TOKENS = {
  ...defaultMarkdownParser.tokens,
  // Single newlines are line breaks on the server too
  softbreak: { node: "hard_break" },
  bullet_list: {
    block: "bullet_list",
    getAttrs: (tok: Token, tokens: Token[], i: number) => ({
      tight: isTight(tokens, i),
      bullet: tok.markup,
      joined: isJoined(tok, tokens, i),
    }),
  },
  ordered_list: {
    block: "ordered_list",
    getAttrs: (tok: Token, tokens: Token[], i: number) => ({
      order: Number(tok.attrGet("start") || 1),
      tight: isTight(tokens, i),
      delimiter: tok.markup,
      joined: isJoined(tok, tokens, i),
    }),
  },
  html_block: {
    node: "html_block",
    getAttrs: (tok: Token) => ({ html: tok.content.replace(/\n$/, "") }),
  },
  html_inline: { node: "html_inline", getAttrs: (tok: Token) => ({ html: tok.content }) },
};

function isTight(tokens: Token[], i: number): boolean {
  while (++i < tokens.length) {
    if (tokens[i].type !== "list_item_open") {
      return tokens[i].hidden;
    }
  }
  return false;
}

const PLAIN_TEXT_TOKENS = {
  ...Object.fromEntries(
    ["paragraph", "list_item", "bullet_list", "ordered_list", "hardbreak", "softbreak"].map(
      (name) => [name, TOKENS[name as keyof typeof TOKENS]],
    ),
  ),
  template_tag: { node: "template_tag", getAttrs: (tok: Token) => ({ name: tok.meta.name }) },
};

function nextIsJoinedList(parent: Node, index: number): boolean {
  const next = index + 1 < parent.childCount ? parent.child(index + 1) : null;
  return !!next && next.attrs.joined === true;
}

const NODES = {
  ...defaultMarkdownSerializer.nodes,
  paragraph(state: MarkdownSerializerState, node: Node, parent: Node, index: number) {
    state.renderInline(node);
    if (nextIsJoinedList(parent, index)) {
      state.ensureNewLine();
    } else {
      state.closeBlock(node);
    }
  },
  bullet_list(state: MarkdownSerializerState, node: Node) {
    state.renderList(node, "  ", () => `${node.attrs.bullet} `);
  },
  ordered_list(state: MarkdownSerializerState, node: Node) {
    const start = node.attrs.order;
    const width = String(start + node.childCount - 1).length + 2;
    state.renderList(node, state.repeat(" ", width), (i) => `${start + i}${node.attrs.delimiter} `);
  },
  hard_break(state: MarkdownSerializerState, node: Node, parent: Node, index: number) {
    for (let i = index + 1; i < parent.childCount; i++) {
      if (parent.child(i).type !== node.type) {
        state.write("\n");
        return;
      }
    }
  },
  html_block(state: MarkdownSerializerState, node: Node) {
    state.write(node.attrs.html);
    state.closeBlock(node);
  },
  html_inline(state: MarkdownSerializerState, node: Node) {
    state.write(node.attrs.html);
  },
  template_tag(state: MarkdownSerializerState, node: Node) {
    state.write(tagText(node.attrs.name));
  },
};

/** Is `text` read back as the same unformatted text? */
function readsAsPlainText(parser: MarkdownParser, text: string, lineStart: boolean): boolean {
  // Mid-line, a leading word keeps line-start syntax such as "1. " inert
  const probe = lineStart ? text : `a ${text}`;
  const doc = parser.parse(probe);
  const paragraph = doc.childCount === 1 ? doc.firstChild : null;
  if (!paragraph || paragraph.type.name !== "paragraph" || paragraph.textContent !== probe) {
    return false;
  }
  let plain = true;
  paragraph.forEach((child) => {
    plain &&= child.isText && child.marks.length === 0;
  });
  return plain;
}

class EscapingState extends MarkdownSerializerState {
  private parser: MarkdownParser | null;
  private minimal: boolean;

  /** With no parser, nothing is escaped; with `minimal`, only what would be misread. */
  constructor(
    serializer: MarkdownSerializer,
    options: MarkdownSerializer["options"],
    parser: MarkdownParser | null,
    minimal: boolean,
  ) {
    super(serializer.nodes, serializer.marks, options);
    this.parser = parser;
    this.minimal = minimal;
  }

  esc(text: string, startOfLine = false): string {
    if (!this.parser || !text) {
      return text;
    }
    // prosemirror-markdown only flags the start of a paragraph, not a line
    // that follows a hard break inside one.
    const inline = (this as unknown as { inlineContext?: { text: string } }).inlineContext;
    const lineStart = startOfLine || (!!inline && inline.text.endsWith("\n"));
    if (this.minimal && readsAsPlainText(this.parser, text, lineStart)) {
      return text;
    }
    return super
      .esc(text, lineStart)
      .replace(/<(?=[A-Za-z/!?])/g, "\\<")
      .replace(/&(?=#?\w+;)/g, "\\&");
  }
}

class EscapingSerializer extends MarkdownSerializer {
  private parser: MarkdownParser;
  private profile: MarkdownProfile;

  constructor(profile: MarkdownProfile, parser: MarkdownParser) {
    super(NODES, defaultMarkdownSerializer.marks, { hardBreakNodeName: "hard_break" });
    this.profile = profile;
    this.parser = parser;
  }

  serialize(content: Node, options = {}): string {
    const opts = { ...this.options, ...options };
    if (this.profile === "plain") {
      return this.render(content, new EscapingState(this, opts, null, false));
    }
    // Text escaped piece by piece can still combine into markup across marks
    // or line breaks, so anything that reads back differently is escaped fully.
    const minimal = this.render(content, new EscapingState(this, opts, this.parser, true));
    if (this.parser.parse(minimal).eq(content)) {
      return minimal;
    }
    return this.render(content, new EscapingState(this, opts, this.parser, false));
  }

  private render(content: Node, state: MarkdownSerializerState): string {
    state.renderContent(content);
    return state.out;
  }
}

const cache = new Map<MarkdownProfile, { parser: MarkdownParser; serializer: MarkdownSerializer }>();

function forProfile(profile: MarkdownProfile) {
  let entry = cache.get(profile);
  if (!entry) {
    const parser =
      profile === "plain"
        ? new MarkdownParser(plainSchema, tokenizer(profile), PLAIN_TEXT_TOKENS)
        : new MarkdownParser(schema, tokenizer(profile), TOKENS);
    entry = { parser, serializer: new EscapingSerializer(profile, parser) };
    cache.set(profile, entry);
  }
  return entry;
}

/** Parse field text into a document. */
export function parseMarkdown(text: string, profile: MarkdownProfile = "markdown"): Node {
  return forProfile(profile).parser.parse(text);
}

/** Write a document back out as field text. */
export function serializeMarkdown(doc: Node, profile: MarkdownProfile = "markdown"): string {
  return forProfile(profile).serializer.serialize(doc);
}
