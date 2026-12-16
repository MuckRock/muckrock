import { mount, unmount } from "svelte";

import LetterPreview from "../components/LetterPreview.svelte";
import { editableText, fetchTemplateLanguage, type TemplateLanguage } from "./letter";

export interface LetterPreviewHandle {
  /** Show the letters for these agencies. */
  setAgencies(ids: string[]): Promise<void>;
  destroy(): void;
}

interface LetterPreviewOptions {
  /** The element the preview goes after */
  after: Element;
  /** Put the cursor in the request text, once the template language is in it */
  focus(): void;
}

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
 * Show the letter each chosen agency gets, from the requester's text.
 *
 * Editing the template language puts the whole letter in the request text and
 * sets edited_boilerplate, as the "Edit Template Language" option does.
 */
export function mountLetterPreview(
  textarea: HTMLTextAreaElement,
  agencyIds: string[],
  { after, focus }: LetterPreviewOptions,
): LetterPreviewHandle {
  const form = textarea.form!;
  const edited = editedField(form);
  const isEdited = () => (edited.type === "checkbox" ? edited.checked : edited.value === "on");
  const noProxy = form.querySelector<HTMLInputElement>('[name="no_proxy"]');
  let language: TemplateLanguage | null = null;
  let loads = 0;

  const target = document.createElement("div");
  target.className = "letter-preview-container";
  after.after(target);
  form.classList.add("has-letter-preview");

  const component = mount(LetterPreview, {
    target,
    props: { id: `${textarea.id || "request"}-letter`, onedit: editTemplate },
  });
  const show = () =>
    component.update({ language, docs: textarea.value, edited: isEdited(), noProxy: !!noProxy?.checked });

  function editTemplate() {
    const text = language && editableText(language, textarea.value);
    if (text == null) {
      return;
    }
    if (edited.type === "checkbox") {
      edited.checked = true;
    } else {
      edited.value = "on";
    }
    form.classList.add("edited-boilerplate");
    textarea.value = text;
    // Reloads the editor and autosaves the draft
    textarea.dispatchEvent(new Event("change", { bubbles: true }));
    focus();
  }

  async function setAgencies(ids: string[]) {
    const load = ++loads;
    const next = await fetchTemplateLanguage(ids).catch(() => null);
    if (load === loads && next) {
      language = next;
      show();
    }
  }

  textarea.addEventListener("input", show);
  textarea.addEventListener("change", show);
  noProxy?.addEventListener("change", show);
  show();
  setAgencies(agencyIds);

  return {
    setAgencies,
    destroy() {
      loads++;
      textarea.removeEventListener("input", show);
      textarea.removeEventListener("change", show);
      noProxy?.removeEventListener("change", show);
      unmount(component);
      target.remove();
      form.classList.remove("has-letter-preview");
    },
  };
}
