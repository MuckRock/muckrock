<script>
  /**
   * A tab for each letter the chosen agencies get: one per state, then one per
   * locality with template language of its own, then one per agency the
   * requester customized a letter for. Each shows its letter as each agency
   * gets it, or as its template; only a customized letter can be edited.
   */
  import { tick } from "svelte";

  import { agencyValues, groupTemplate, isProxied, tabsOf } from "../js/letter";
  import { letterEditor } from "../js/letterEditor";

  let { id, onletter } = $props();

  let language = $state(null);
  let docs = $state("");
  let letters = $state({});
  let noProxy = $state(false);
  let selected = $state(null);
  let panel = $state();
  /** The agency each tab's letter is shown to, by tab key, or TEMPLATE */
  let previews = $state({});
  /** Agencies given letters of their own this visit, kept even once undone back to the template */
  let customizing = $state({});

  const TEMPLATE = "template";

  /** Show the letters for this template language, the requester's text, and their choices. */
  export function update(next) {
    language = next.language;
    docs = next.docs;
    letters = next.letters;
    noProxy = next.noProxy;
  }

  const list = new Intl.ListFormat("en", { type: "conjunction" });

  let custom = $derived(new Set([...Object.keys(letters), ...Object.keys(customizing)].map(Number)));
  let tabs = $derived(language ? tabsOf(language, custom) : []);
  let current = $derived(tabs.find((tab) => tab.key === selected) ?? tabs[0]);
  let name = $derived(current ? tabName(current) : "");
  let descriptions = $derived(Object.fromEntries((language?.tags ?? []).map((tag) => [tag.name, tag.description])));
  let previewed = $derived.by(() => {
    if (!current) return null;
    const choice = previews[current.key];
    if (choice === TEMPLATE && !current.custom) return null;
    return current.agencies.find((agency) => String(agency.id) === choice) ?? current.agencies[0];
  });
  let values = $derived(previewed ? agencyValues(previewed, noProxy) : {});
  let template = $derived(current ? groupTemplate(language, current.group) : null);
  let text = $derived(current?.custom ? (letters[current.agencies[0].id] ?? template) : template);
  let proxied = $derived(current ? current.agencies.filter((agency) => isProxied(agency, noProxy)) : []);

  function tabName(tab) {
    return tab.custom ? tab.agencies[0].name : tab.group.name;
  }

  function agencyNames(agencies) {
    return list.format(agencies.map((agency) => agency.name));
  }

  async function choose(key, focus = false) {
    selected = key;
    if (focus) {
      await tick();
      document.getElementById(`${id}-tab-${key}`)?.focus();
    }
  }

  function tabKeydown(event, index) {
    const last = tabs.length - 1;
    const moves = {
      ArrowRight: index === last ? 0 : index + 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    };
    if (event.key in moves) {
      event.preventDefault();
      choose(tabs[moves[event.key]].key, true);
    }
  }

  async function customize(agency) {
    customizing[agency.id] = true;
    selected = `agency-${agency.id}`;
    await tick();
    panel?.querySelector(".ProseMirror")?.focus();
  }
</script>

<section class="letter-preview" aria-labelledby="{id}-heading">
  <h3 id="{id}-heading" class="letter-preview__heading">
    {tabs.length > 1 ? `Your ${tabs.length} letters` : "Your letter"}
  </h3>

  {#if !language}
    <p class="letter-preview__note">Loading the letter…</p>
  {:else if !current}
    <p class="letter-preview__note">Choose an agency to see the letter it gets.</p>
  {:else}
    {#if tabs.length > 1}
      <div class="letter-preview__tabs" role="tablist" aria-labelledby="{id}-heading">
        {#each tabs as tab, index (tab.key)}
          <button
            type="button"
            role="tab"
            id="{id}-tab-{tab.key}"
            class="letter-preview__tab"
            aria-selected={tab.key === current.key}
            aria-controls="{id}-panel"
            tabindex={tab.key === current.key ? 0 : -1}
            onclick={() => choose(tab.key)}
            onkeydown={(event) => tabKeydown(event, index)}
          >
            {tabName(tab)}{#if tab.custom}<span class="letter-preview__written">, customized</span>{/if}
          </button>
        {/each}
      </div>
    {/if}

    <div
      class="letter-preview__panel"
      id="{id}-panel"
      role={tabs.length > 1 ? "tabpanel" : undefined}
      aria-labelledby={tabs.length > 1 ? `${id}-tab-${current.key}` : undefined}
      bind:this={panel}
    >
      <div class="letter-preview__to">
        <label for="{id}-to">To</label>
        <select
          id="{id}-to"
          value={previewed ? String(previewed.id) : TEMPLATE}
          onchange={(event) => (previews[current.key] = event.currentTarget.value)}
        >
          {#each current.agencies as agency (agency.id)}
            <option value={String(agency.id)}>{agency.name}</option>
          {/each}
          {#if !current.custom}
            <option value={TEMPLATE}>Any {name} agency (template)</option>
          {/if}
        </select>
        {#if !current.custom && previewed && text != null}
          <button type="button" class="letter-preview__customize" onclick={() => customize(previewed)}>
            Customize letter
          </button>
        {/if}
      </div>

      {#if text == null}
        <p class="letter-preview__note">There’s no template language for {name} yet.</p>
      {:else}
        {#key current.key}
          <div
            class="letter-preview__editor"
            use:letterEditor={{
              text,
              template,
              values,
              docs,
              descriptions,
              label: `${name} letter`,
              editable: current.custom,
              onchange: (changed) => {
                const [agency] = current.agencies;
                customizing[agency.id] = true;
                onletter(agency.id, changed);
              },
            }}
          ></div>
        {/key}
      {/if}

      {#if current.custom}
        <p class="letter-preview__note">
          Only {name} gets this letter. Undo your changes to send it our template language for {current.group.name}
          again.
        </p>
      {/if}
      {#if proxied.length}
        <p class="letter-preview__note">
          Only state residents can file with {agencyNames(proxied)}, so one of our volunteer filers sends it for
          you.
        </p>
      {/if}
    </div>
  {/if}
</section>
