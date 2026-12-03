<script>
  /**
   * Replace an agency's primary email, or switch it to snail mail.
   *
   * Changes the agency's contact info only: no request moves and nothing is
   * sent.  Resending is the repair form's job.
   */
  import EmailAutocomplete from "./EmailAutocomplete.svelte";

  let { data = {}, csrfToken = "", action = "", emailSearchUrl = "" } = $props();

  let primaries = $derived(
    (data.channels ?? [])
      .filter((c) => c.is_primary)
      .map((c) => c.email.toLowerCase()),
  );
  let portalDomains = $derived(data.portal_domains ?? []);

  let newEmail = $state("");
  let snailMail = $state(false);

  // Same domain rule as the server's classify_address()
  let isPortal = $derived.by(() => {
    const domain = newEmail.split("@")[1]?.trim().toLowerCase() ?? "";
    return portalDomains.some(
      (portal) => domain === portal || domain.endsWith("." + portal),
    );
  });
  let alreadyPrimary = $derived(
    primaries.length === 1 && primaries[0] === newEmail.trim().toLowerCase(),
  );
  let canSubmit = $derived(
    snailMail || (!!newEmail.trim() && !isPortal && !alreadyPrimary),
  );
</script>

<form method="POST" {action} class="review-agency-contact-form">
  <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken} />
  <input type="hidden" name="contact" value="true" />

  {#if !snailMail}
    <EmailAutocomplete
      label="New primary email"
      name="new_email"
      url={emailSearchUrl}
      bind:value={newEmail}
    />
  {/if}

  <button type="submit" class="primary button" disabled={!canSubmit}>
    {snailMail ? "Switch to snail mail" : "Change primary email"}
  </button>

  <label>
    <input type="checkbox" name="snail_mail" bind:checked={snailMail} />
    No email: send requests by snail mail
    {#if snailMail}
      <small>(removes the primary email and fax)</small>
    {/if}
  </label>

  {#if isPortal && !snailMail}
    <p class="repair-form__error" role="alert">
      {newEmail} is a portal notification address. Mail sent to it does not
      reach the agency &mdash; choose the agency's own mailbox.
    </p>
  {/if}
</form>
