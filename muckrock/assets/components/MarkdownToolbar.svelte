<script>
  /**
   * Formatting buttons for the Markdown editor.
   *
   * Follows the ARIA toolbar pattern: one Tab stop, arrow keys move between
   * buttons. Buttons never take focus from the editor on click.
   */
  import { ariaShortcut, shortcutLabel } from "../js/markdownEditor/commands";

  let { items, label = "Formatting", controls, onCommand } = $props();

  let states = $state({});
  let focusIndex = $state(0);

  /** Show which buttons are pressed and which are available. */
  export function setState(next) {
    states = next;
  }

  function keydown(event) {
    const last = items.length - 1;
    const moves = {
      ArrowRight: focusIndex === last ? 0 : focusIndex + 1,
      ArrowLeft: focusIndex === 0 ? last : focusIndex - 1,
      Home: 0,
      End: last,
    };
    if (event.key in moves) {
      event.preventDefault();
      focusIndex = moves[event.key];
      event.currentTarget.querySelectorAll("button")[focusIndex].focus();
    }
  }

  function click(item, index) {
    focusIndex = index;
    if (states[item.name]?.enabled !== false) {
      onCommand(item.name);
    }
  }
</script>

<!-- svelte-ignore a11y_interactive_supports_focus (its buttons take focus, one at a time) -->
<div
  class="markdown-toolbar"
  role="toolbar"
  aria-label={label}
  aria-controls={controls}
  onkeydown={keydown}
>
  {#each items as item, index (item.name)}
    <button
      type="button"
      class="markdown-toolbar__button markdown-toolbar__button--{item.name}"
      tabindex={index === focusIndex ? 0 : -1}
      aria-label={item.label}
      aria-pressed={item.toggle ? !!states[item.name]?.active : undefined}
      aria-disabled={states[item.name]?.enabled === false}
      aria-keyshortcuts={item.key ? ariaShortcut(item.key) : undefined}
      title={item.key ? `${item.label} (${shortcutLabel(item.key)})` : item.label}
      onmousedown={(event) => event.preventDefault()}
      onclick={() => click(item, index)}
    >
      {#if item.name === "bold"}
        <b aria-hidden="true">B</b>
      {:else if item.name === "italic"}
        <i aria-hidden="true">I</i>
      {:else}
        <svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16">
          {#if item.name === "link"}
            <path
              d="M6.5 9.5l3-3M7 4.5l1.2-1.2a2.5 2.5 0 013.5 3.5L10.5 8M9 11.5l-1.2 1.2a2.5 2.5 0 01-3.5-3.5L5.5 8"
            />
          {:else if item.name === "bulletList"}
            <path d="M6 4h8M6 8h8M6 12h8" />
            <circle cx="2.5" cy="4" r="1" />
            <circle cx="2.5" cy="8" r="1" />
            <circle cx="2.5" cy="12" r="1" />
          {:else if item.name === "orderedList"}
            <path d="M6 4h8M6 8h8M6 12h8M2 2.5h1v3M1.5 9.5h2l-2 3h2" />
          {:else if item.name === "undo"}
            <path d="M5 3L2 6l3 3M2 6h7.5a4 4 0 010 8H7" />
          {:else if item.name === "redo"}
            <path d="M11 3l3 3-3 3M14 6H6.5a4 4 0 000 8H9" />
          {/if}
        </svg>
      {/if}
    </button>
  {/each}
</div>
