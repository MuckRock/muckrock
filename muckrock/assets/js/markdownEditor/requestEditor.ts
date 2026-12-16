import { Selection, TextSelection, type EditorState } from "prosemirror-state";

import { mountMarkdownEditor, type MarkdownEditor } from "./editor";
import { parseMarkdown, serializeMarkdown } from "./markdown";
import {
  parseTemplate,
  requestDoc,
  requestedDocs,
  requestedDocsRange,
  requestTemplatePlugin,
  serializeBlocks,
  templateOf,
  templateTagView,
  withTemplate,
  type RequestTemplate,
  type TagValues,
} from "./requestTemplate";

/** The agency endpoint's answer: see agency.views.template_language */
export interface TemplateLanguage {
  intro: string | null;
  outro: string | null;
  tags: { name: string; description: string }[];
  agencies: { id: number; name: string; values: TagValues }[];
}

export interface RequestEditor {
  editor: MarkdownEditor;
  /** Load the template and previews for these agencies. */
  setAgencies(ids: string[]): Promise<void>;
  destroy(): void;
}

const TEMPLATE_LANGUAGE_URL = "/agency/template-language/";

const EDITED_NOTE =
  "You’ve changed the template language, so every agency gets this text as written, " +
  "with its placeholders filled in.";

export async function fetchTemplateLanguage(ids: string[]): Promise<TemplateLanguage> {
  const query = new URLSearchParams(ids.map((id) => ["agencies", id]));
  const response = await fetch(`${TEMPLATE_LANGUAGE_URL}?${query}`, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(`Template language request failed: ${response.status}`);
  }
  return response.json();
}

function option(text: string, value: string): HTMLOptionElement {
  const element = document.createElement("option");
  element.value = value;
  element.textContent = text;
  return element;
}

const toTemplate = (language: TemplateLanguage | null): RequestTemplate | null =>
  language?.intro != null ? parseTemplate(language.intro, language.outro ?? "") : null;

/** The form's edited_boilerplate field, added if the page doesn't render one. */
function editedField(form: HTMLFormElement): HTMLInputElement {
  let field = form.querySelector<HTMLInputElement>('[name="edited_boilerplate"]');
  if (!field) {
    field = document.createElement("input");
    field.type = "hidden";
    field.name = "edited_boilerplate";
    form.append(field);
  }
  return field;
}

/**
 * Show the whole request in the editor: the template language for the chosen
 * agencies, with the requester's text in place of `{ requested docs }`.
 *
 * The textarea keeps only the requester's text while the template language is
 * unchanged, so each agency still gets its own jurisdiction's template. Once
 * the template language is changed, the textarea holds the whole request and
 * edited_boilerplate is set, as the "Edit Template Language" option does.
 */
export async function mountRequestEditor(
  textarea: HTMLTextAreaElement,
  agencyIds: string[],
): Promise<RequestEditor> {
  const form = textarea.form!;
  const edited = editedField(form);
  const isEdited = () => (edited.type === "checkbox" ? edited.checked : edited.value === "on");

  let language = await fetchTemplateLanguage(agencyIds).catch(() => null);
  let template = toTemplate(language);
  let descriptions: TagValues = {};
  let loads = 0;
  let destroyed = false;

  const status = document.createElement("p");
  status.className = "request-template__status";
  status.setAttribute("aria-live", "polite");

  function setEdited(value: boolean) {
    if (edited.type === "checkbox") {
      edited.checked = value;
    } else {
      edited.value = value ? "on" : "";
    }
    form.classList.toggle("edited-boilerplate", value);
    status.textContent = value ? EDITED_NOTE : "";
  }

  function toText(state: EditorState): string {
    const current = templateOf(state);
    if (!current) {
      return serializeMarkdown(state.doc, "plain");
    }
    const docs = requestedDocs(state.doc, current);
    setEdited(docs === null);
    return serializeBlocks(docs ?? state.doc.content);
  }

  const editor = mountMarkdownEditor(textarea, {
    profile: "plain",
    toolbar: ["bulletList", "orderedList", "undo", "redo"],
    toDoc(text) {
      const doc = parseMarkdown(text, "plain");
      return template && !isEdited() ? requestDoc(template, doc.content) : doc;
    },
    toText,
    plugins: [requestTemplatePlugin(() => template, textarea.placeholder)],
  });
  const { view } = editor;
  editor.element.after(status);

  // Not a <label>: the composer hides the labels in the request field
  const preview = document.createElement("div");
  preview.className = "template-preview";
  const previewLabel = document.createElement("span");
  previewLabel.id = `${textarea.id || "request"}-preview-label`;
  previewLabel.textContent = "Preview for";
  const select = document.createElement("select");
  select.setAttribute("aria-labelledby", previewLabel.id);
  preview.append(previewLabel, select);
  editor.element.querySelector(".markdown-editor__header")?.append(preview);
  select.addEventListener("change", () => showPreview());

  function showPreview() {
    const agency = language?.agencies.find(({ id }) => String(id) === select.value);
    view.setProps({ nodeViews: { template_tag: templateTagView(agency?.values ?? null, descriptions) } });
  }

  function showLanguage() {
    descriptions = Object.fromEntries((language?.tags ?? []).map((tag) => [tag.name, tag.description]));
    const selected = select.value;
    select.replaceChildren(
      option("Placeholders", ""),
      ...(language?.agencies ?? []).map(({ id, name }) => option(name, String(id))),
    );
    select.value = [...select.options].some((option) => option.value === selected) ? selected : "";
    preview.hidden = !language?.agencies.length;
    form.classList.toggle("has-request-template", templateOf(view.state) !== null);
    showPreview();
  }

  showLanguage();
  const range = template && requestedDocsRange(view.state.doc, template);
  status.textContent = template && !requestedDocs(view.state.doc, template) ? EDITED_NOTE : "";

  // Start where the requester's own text ends
  if (range) {
    const $end = view.state.doc.resolve(range.to);
    view.dispatch(view.state.tr.setSelection(Selection.near($end, -1)));
  }

  return {
    editor,
    async setAgencies(ids) {
      const load = ++loads;
      const next = await fetchTemplateLanguage(ids).catch(() => null);
      if (destroyed || load !== loads || !next) {
        return;
      }
      language = next;
      const nextTemplate = toTemplate(next);
      const { state } = view;
      const current = templateOf(state);
      const currentRange = current ? requestedDocsRange(state.doc, current) : null;
      const docs = current ? requestedDocs(state.doc, current) : isEdited() ? null : state.doc.content;
      if (docs && nextTemplate) {
        const doc = requestDoc(nextTemplate, docs);
        if (!doc.eq(state.doc)) {
          const offset = state.selection.from - (currentRange?.from ?? 0);
          const tr = state.tr.replaceWith(0, state.doc.content.size, doc.content);
          const from = requestedDocsRange(tr.doc, nextTemplate)!.from;
          const pos = Math.min(Math.max(from + offset, from), tr.doc.content.size);
          tr.setSelection(TextSelection.near(tr.doc.resolve(pos)));
          view.dispatch(withTemplate(tr, nextTemplate).setMeta("addToHistory", false));
        }
        template = nextTemplate;
      }
      showLanguage();
    },
    destroy() {
      destroyed = true;
      editor.destroy();
      status.remove();
      form.classList.remove("has-request-template");
    },
  };
}
