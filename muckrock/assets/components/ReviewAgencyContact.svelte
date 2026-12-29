<script>
  /**
   * Replace an agency's primary email and/or fax, or switch it to snail mail.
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
  let brokenFaxes = $derived(data.broken_faxes ?? []);

  let newEmail = $state("");
  let newFax = $state("");
  const uid = $props.id();
  const faxId = `${uid}-fax`;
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
  // US numbers only, as the server parses them: E.164 is +1 and ten digits
  let faxBroken = $derived.by(() => {
    let digits = newFax.replace(/\D/g, "");
    if (digits.length === 11 && digits.startsWith("1")) digits = digits.slice(1);
    return digits.length === 10 && brokenFaxes.includes(`+1${digits}`);
  });
  let hasEmail = $derived(!!newEmail.trim() && !alreadyPrimary);
  let hasFax = $derived(!!newFax.trim());
  let canSubmit = $derived(
    snailMail || ((hasEmail || hasFax) && !(newEmail.trim() && isPortal)),
  );
  let submitLabel = $derived.by(() => {
    if (snailMail) return "Switch to snail mail";
    if (hasEmail && hasFax) return "Change primary email and fax";
    if (hasFax) return "Change primary fax";
    return "Change primary email";
  });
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
    <div class="review-agency-contact-form__fax">
      <label for={faxId} class="repair-field__label">New primary fax</label>
      <input
        id={faxId}
        type="tel"
        name="new_fax"
        autocomplete="off"
        placeholder="(555) 555-5555"
        bind:value={newFax}
      />
    </div>
  {/if}

  <button type="submit" class="primary button" disabled={!canSubmit}>
    {submitLabel}
  </button>

  <label>
    <input type="checkbox" name="snail_mail" bind:checked={snailMail} />
    No email or fax: send requests by snail mail
    {#if snailMail}
      <small>(unsets the primary email and fax)</small>
    {/if}
  </label>

  {#if faxBroken && !snailMail}
    <p class="repair-channel__warning" role="status">
      {newFax} is flagged as broken. You can still save it, but requests
      will not be faxed to it until its error is cleared in the admin.
    </p>
  {/if}

  {#if isPortal && !snailMail}
    <p class="repair-form__error" role="alert">
      {newEmail} is a portal notification address. Mail sent to it does not
      reach the agency &mdash; choose the agency's own mailbox.
    </p>
  {/if}
</form>
