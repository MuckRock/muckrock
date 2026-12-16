import type { RequestEditor } from "./markdownEditor/requestEditor";

const PLAIN_TEXT_PREFERENCE = "composer-plain-text";

function prefersPlainText(): boolean {
  try {
    return localStorage.getItem(PLAIN_TEXT_PREFERENCE) === "1";
  } catch {
    return false;
  }
}

function setPrefersPlainText(plain: boolean) {
  try {
    if (plain) {
      localStorage.setItem(PLAIN_TEXT_PREFERENCE, "1");
    } else {
      localStorage.removeItem(PLAIN_TEXT_PREFERENCE);
    }
  } catch {
    // Without storage the choice lasts until the page is left
  }
}

export interface ComposerEditor {
  /** Show the template language and previews for the chosen agencies. */
  setAgencies(ids: string[]): void;
}

/**
 * Show the whole request in an editor with a list toolbar, where the server enabled it.
 *
 * The text is still sent to agencies as typed. A button switches back to the
 * plain textarea, and the choice is remembered in this browser.
 */
export function setUpComposerEditor(agencyIds: string[]): ComposerEditor | null {
  const textarea = document.querySelector<HTMLTextAreaElement>("textarea[data-markdown-editor]");
  if (!textarea) {
    return null;
  }
  let request: RequestEditor | null = null;
  let mounting = false;
  let agencies = agencyIds;

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "composer-editor-toggle";
  textarea.after(toggle);
  const showMode = () => {
    toggle.textContent = request ? "Switch to plain text" : "Switch to the request editor";
  };

  async function useEditor(focus: boolean) {
    mounting = true;
    const mountedFor = agencies;
    const { mountRequestEditor } = await import("./markdownEditor/requestEditor");
    request = await mountRequestEditor(textarea!, mountedFor);
    mounting = false;
    showMode();
    if (agencies !== mountedFor) {
      request.setAgencies(agencies);
    }
    if (focus) {
      request.editor.focus();
    }
  }

  function usePlainText(focus: boolean) {
    request?.destroy();
    request = null;
    showMode();
    // Lets the composer resize the textarea to its text
    textarea!.dispatchEvent(new Event("change", { bubbles: true }));
    if (focus) {
      textarea!.focus();
    }
  }

  toggle.addEventListener("click", () => {
    if (mounting) {
      return;
    }
    setPrefersPlainText(!!request);
    if (request) {
      usePlainText(true);
    } else {
      useEditor(true);
    }
  });

  if (prefersPlainText()) {
    showMode();
  } else {
    useEditor(false);
  }

  return {
    setAgencies(ids) {
      agencies = ids;
      request?.setAgencies(ids);
    },
  };
}
