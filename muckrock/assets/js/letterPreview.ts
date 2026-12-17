import { mount, unmount } from "svelte";

import LetterTabs from "../components/LetterTabs.svelte";
import { fetchTemplateLanguage, type LetterKind, type Letters, type TemplateLanguage } from "./letter";

const KINDS: LetterKind[] = ["agencies", "jurisdictions"];

export interface LetterPreviewHandle {
  /** Show the letters for these agencies. */
  setAgencies(ids: string[]): Promise<void>;
  destroy(): void;
}

/** The form's letters field, added if the page doesn't render one. */
function lettersField(form: HTMLFormElement): HTMLInputElement {
  let field = form.querySelector<HTMLInputElement>('[name="letters"]');
  if (!field) {
    field = document.createElement("input");
    field.type = "hidden";
    field.name = "letters";
    form.append(field);
  }
  return field;
}

function readLetters(field: HTMLInputElement): Letters {
  try {
    const letters = JSON.parse(field.value || "{}");
    const isMap = (value: unknown) => !!value && typeof value === "object" && !Array.isArray(value);
    if (!isMap(letters)) {
      return {};
    }
    return Object.fromEntries(KINDS.filter((kind) => isMap(letters[kind])).map((kind) => [kind, letters[kind]]));
  } catch {
    return {};
  }
}

/**
 * Show each letter the chosen agencies get, below the request text.
 *
 * A letter the requester changes is kept in the form's letters field, for its agency or its group.
 * A request whose whole text was edited in the old composer gets no letters.
 */
export function mountLetterPreview(
  textarea: HTMLTextAreaElement,
  agencyIds: string[],
  after: Element,
): LetterPreviewHandle | null {
  const form = textarea.form!;
  const edited = form.querySelector<HTMLInputElement>('[name="edited_boilerplate"]');
  if (edited?.checked) {
    return null;
  }
  const field = lettersField(form);
  const noProxy = form.querySelector<HTMLInputElement>('[name="no_proxy"]');
  let letters = readLetters(field);
  let language: TemplateLanguage | null = null;
  let loads = 0;

  const target = document.createElement("div");
  target.className = "letter-preview-container";
  after.after(target);
  form.classList.add("has-letter-preview");

  function setLetter(kind: LetterKind, id: number, text: string | null) {
    const texts = { ...letters[kind], [id]: text ?? "" };
    if (text == null) {
      delete texts[id];
    }
    letters = { ...letters, [kind]: texts };
    if (!Object.keys(texts).length) {
      delete letters[kind];
    }
    field.value = JSON.stringify(letters);
    // Autosaves the draft
    field.dispatchEvent(new Event("change", { bubbles: true }));
    show();
  }

  const component = mount(LetterTabs, {
    target,
    props: { id: `${textarea.id || "request"}-letters`, onletter: setLetter },
  });
  const show = () =>
    component.update({ language, docs: textarea.value, letters, noProxy: !!noProxy?.checked });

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
