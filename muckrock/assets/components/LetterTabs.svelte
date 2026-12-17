<script>
  /**
   * A tab for each state the chosen agencies are in, holding the letter its
   * agencies get in an editor the requester can unlock to write their own.
   */
  import { tick } from "svelte";

  import { agencyLetter, isProxied, sharedValues, statesOf, stateText } from "../js/letter";
  import { letterEditor } from "../js/letterEditor";

  let { id, onletter } = $props();

  let language = $state(null);
  let docs = $state("");
  let letters = $state({});
  let noProxy = $state(false);
  let selected = $state(null);
  let confirming = $state(null);
  let panel = $state();
  let warning = $state();

  /** Show the letters for this template language, the requester's text, and their choices. */
  export function update(next) {
    language = next.language;
    docs = next.docs;
    letters = next.letters;
    noProxy = next.noProxy;
  }

  const list = new Intl.ListFormat("en", { type: "conjunction" });

  let states = $derived(language ? statesOf(language) : []);
  let current = $derived(states.find(({ state }) => state.id === selected) ?? states[0]);
  let descriptions = $derived(Object.fromEntries((language?.tags ?? []).map((tag) => [tag.name, tag.description])));
  let text = $derived(current ? stateText(language, current.state, letters) : null);
  let written = $derived(current ? current.state.id in letters : false);
  let proxied = $derived(current ? current.agencies.filter((agency) => isProxied(agency, noProxy)) : []);

  function agencyNames(agencies) {
    return list.format(agencies.map((agency) => agency.name));
  }

  async function choose(stateId, focus = false) {
    selected = stateId;
    confirming = null;
    if (focus) {
      await tick();
      document.getElementById(`${id}-tab-${stateId}`)?.focus();
    }
  }

  function tabKeydown(event, index) {
    const last = states.length - 1;
    const moves = {
      ArrowRight: index === last ? 0 : index + 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    };
    if (event.key in moves) {
      event.preventDefault();
      choose(states[moves[event.key]].state.id, true);
    }
  }

  async function ask(action) {
    confirming = action;
    await tick();
    warning?.focus();
  }

  function confirm() {
    const stateId = current.state.id;
    confirming = null;
    onletter(stateId, written ? null : text);
  }

  async function cancel() {
    confirming = null;
    await tick();
    panel?.querySelector(".letter-preview__edit")?.focus();
  }
</script>

{#snippet letterParts(parts)}
  <!-- One line, since the letter's whitespace is shown as it is -->
  <div class="letter-preview__letter">{#each parts as part, index (index)}<span class={{ "letter-preview__docs": part.kind === "docs", "is-empty": part.kind === "docs" && !part.text, "letter-preview__value": part.kind === "value", "template-tag": part.kind === "tag" }}>{part.text || "The documents you describe above go here."}</span>{/each}</div>
{/snippet}

<section class="letter-preview" aria-labelledby="{id}-heading">
  <h3 id="{id}-heading" class="letter-preview__heading">
    {states.length > 1 ? `Your letters to ${states.length} states` : "Your letter"}
  </h3>

  {#if !language}
    <p class="letter-preview__note">Loading the letter…</p>
  {:else if !current}
    <p class="letter-preview__note">Choose an agency to see the letter it gets.</p>
  {:else}
    {#if states.length > 1}
      <div class="letter-preview__tabs" role="tablist" aria-labelledby="{id}-heading">
        {#each states as { state }, index (state.id)}
          <button
            type="button"
            role="tab"
            id="{id}-tab-{state.id}"
            class="letter-preview__tab"
            aria-selected={state.id === current.state.id}
            aria-controls="{id}-panel"
            tabindex={state.id === current.state.id ? 0 : -1}
            onclick={() => choose(state.id)}
            onkeydown={(event) => tabKeydown(event, index)}
          >
            {state.name}{#if state.id in letters}<span class="letter-preview__written">, your own</span>{/if}
          </button>
        {/each}
      </div>
    {/if}

    <div
      class="letter-preview__panel"
      id="{id}-panel"
      role={states.length > 1 ? "tabpanel" : undefined}
      aria-labelledby={states.length > 1 ? `${id}-tab-${current.state.id}` : undefined}
      bind:this={panel}
    >
      <p class="letter-preview__agency">To {agencyNames(current.agencies)}</p>

      {#if text == null}
        <p class="letter-preview__note">There’s no template language for {current.state.name} yet.</p>
      {:else}
        {#key current.state.id}
          <div
            class="letter-preview__editor"
            use:letterEditor={{
              text,
              editable: written,
              values: sharedValues(current.agencies, noProxy),
              docs,
              descriptions,
              label: `Letter to ${current.state.name} agencies`,
              onchange: (changed) => onletter(current.state.id, changed),
            }}
          ></div>
        {/key}
      {/if}

      {#if written}
        <p class="letter-preview__note">
          You wrote this letter, so {current.agencies.length > 1 ? "these agencies get" : "this agency gets"} it
          instead of our template language for {current.state.name}. Your request above still goes where it says.
        </p>
      {/if}
      {#if proxied.length}
        <p class="letter-preview__note">
          Only state residents can file with {agencyNames(proxied)}, so one of our volunteer filers in
          {current.state.name} sends it for you.
        </p>
      {/if}

      {#if current.agencies.length > 1}
        <details class="letter-preview__agency-letters">
          <summary>Each agency’s letter</summary>
          {#each current.agencies as agency (agency.id)}
            {@const parts = agencyLetter(language, agency, docs, { letters, noProxy })}
            {#if parts}
              <h4 class="letter-preview__agency-name">{agency.name}</h4>
              {@render letterParts(parts)}
            {/if}
          {/each}
        </details>
      {/if}

      {#if text != null}
        {#if confirming}
          <div
            class="letter-preview__warning"
            role="group"
            aria-labelledby="{id}-warning"
            tabindex="-1"
            bind:this={warning}
          >
            <p id="{id}-warning">
              {#if confirming === "edit"}
                <strong>Write your own {current.state.name} letter?</strong>
                {current.agencies.length > 1 ? "These agencies get" : "This agency gets"} your version instead of the
                template language we keep up to date for {current.state.name}.
              {:else}
                <strong>Use our template language for {current.state.name} again?</strong>
                Your changes to this letter will be lost.
              {/if}
            </p>
            <button type="button" class="letter-preview__confirm" onclick={confirm}>
              {confirming === "edit" ? "Edit this letter" : "Use the template language"}
            </button>
            <button type="button" class="letter-preview__cancel" onclick={cancel}>Cancel</button>
          </div>
        {:else if written}
          <button type="button" class="letter-preview__edit" onclick={() => ask("reset")}>
            Use the template language again…
          </button>
        {:else}
          <button type="button" class="letter-preview__edit" onclick={() => ask("edit")}>
            Edit the {current.state.name} letter…
          </button>
        {/if}
      {/if}
    </div>
  {/if}
</section>
