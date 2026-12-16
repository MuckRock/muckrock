<script>
  /**
   * The letter the chosen agencies in each state get, built from the
   * requester's text, with a way to edit the template language behind a warning.
   */
  import { tick } from "svelte";

  import { stateLetters, templateGroups, templateLabel } from "../js/letter";
  import { tagText } from "../js/markdownEditor/templateTags";

  let { id, onedit } = $props();

  let language = $state(null);
  let docs = $state("");
  let edited = $state(false);
  let noProxy = $state(false);
  let confirming = $state(false);
  let editButton = $state();
  let warning = $state();

  /** Show the letters for this template language, the requester's text, and their choices. */
  export function update(next) {
    language = next.language;
    docs = next.docs;
    edited = next.edited;
    noProxy = next.noProxy;
    if (edited) {
      confirming = false;
    }
  }

  // Past this many letters, only the first starts open
  const OPEN_LETTERS = 3;
  const EMPTY_DOCS = "The documents you describe above go here.";
  const PART_CLASSES = {
    docs: "letter-preview__docs",
    value: "letter-preview__value",
    tag: "template-tag",
  };
  const list = new Intl.ListFormat("en", { type: "conjunction" });

  let letters = $derived(language ? stateLetters(language, docs, { edited, noProxy }) : []);
  let descriptions = $derived(Object.fromEntries((language?.tags ?? []).map((tag) => [tag.name, tag.description])));
  let canEdit = $derived(!edited && letters.length > 0 && language.editable != null);
  let otherTemplates = $derived(
    (language ? templateGroups(language) : [])
      .map((group) => group.template)
      .filter((other) => other.id !== language?.editable)
      .map(templateLabel),
  );

  function agencyNames(agencies, most = 3) {
    const names = agencies.map((agency) => agency.name);
    if (names.length <= most) {
      return list.format(names);
    }
    return list.format([...names.slice(0, most - 1), `${names.length - most + 1} more agencies`]);
  }

  function partClass(part) {
    const name = PART_CLASSES[part.kind];
    return part.kind === "docs" && !part.text ? `${name} is-empty` : name;
  }

  function partTitle(part, letter) {
    if (part.kind === "tag") {
      return descriptions[part.tag];
    }
    if (part.kind !== "value") {
      return undefined;
    }
    return part.tag === "agency name" && letter.agencies.length > 1
      ? list.format(letter.agencies.map((agency) => agency.name))
      : tagText(part.tag);
  }

  async function ask() {
    confirming = true;
    await tick();
    warning?.focus();
  }

  async function cancel() {
    confirming = false;
    await tick();
    editButton?.focus();
  }
</script>

{#snippet letterText(letter)}
  <!-- One line, since the letter's whitespace is shown as it is -->
  <div class="letter-preview__letter">{#each letter.parts as part, index (index)}<span class={partClass(part)} title={partTitle(part, letter)}>{part.text || EMPTY_DOCS}</span>{/each}</div>
  {#if letter.proxied}
    <p class="letter-preview__note">
      Only state residents can file this request, so one of our volunteer filers in {letter.state} sends it for
      you.
    </p>
  {/if}
{/snippet}

<section class="letter-preview" aria-labelledby="{id}-heading">
  <div class="letter-preview__header">
    <h3 id="{id}-heading" class="letter-preview__heading">
      {letters.length > 1 ? `Preview your ${letters.length} letters` : "Preview your letter"}
    </h3>
    {#if letters.length === 1}
      <p class="letter-preview__agency">To {agencyNames(letters[0].agencies)}</p>
    {/if}
  </div>

  {#if letters.length === 1}
    {@render letterText(letters[0])}
  {:else if letters.length}
    <p class="letter-preview__note letter-preview__intro">
      {edited
        ? "Every agency gets your version, with its state’s details filled in."
        : "Each state’s agencies get the template language for that state."}
    </p>
    {#each letters as letter, index (letter.agencies[0].id)}
      <details class="letter-preview__state" open={letters.length <= OPEN_LETTERS || index === 0}>
        <summary>
          <span class="letter-preview__state-name">{letter.state}</span>
          <span class="letter-preview__agencies">
            {agencyNames(letter.agencies)}{letter.proxied ? ", sent by a volunteer filer" : ""}
          </span>
        </summary>
        {@render letterText(letter)}
      </details>
    {/each}
  {:else if !language}
    <p class="letter-preview__note">Loading the letter…</p>
  {:else}
    <p class="letter-preview__note">Choose an agency to see the letter it gets.</p>
  {/if}

  {#if edited && letters.length === 1}
    <p class="letter-preview__note">
      You’ve edited the template language, so this agency gets your version, with the placeholders in &#123;
      brackets &#125; filled in.
    </p>
  {/if}

  {#if canEdit}
    {#if confirming}
      <div
        class="letter-preview__warning"
        role="group"
        aria-labelledby="{id}-warning"
        tabindex="-1"
        bind:this={warning}
      >
        <p id="{id}-warning">
          <strong>Edit the template language?</strong>
          {#if otherTemplates.length}
            Every agency will get your version of the standard template, including those that would get the
            {otherTemplates.join(" or the ")}.
          {:else}
            Every agency will get your version of the letter, instead of the template language we keep up to
            date.
          {/if}
          You can’t switch back to the template once you’ve edited it.
        </p>
        <button type="button" class="letter-preview__confirm" onclick={onedit}>Edit the template language</button>
        <button type="button" class="letter-preview__cancel" onclick={cancel}>Cancel</button>
      </div>
    {:else}
      <button type="button" class="letter-preview__edit" bind:this={editButton} onclick={ask}>
        Edit the template language…
      </button>
    {/if}
  {/if}
</section>
