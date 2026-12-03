/// <reference types="vite/client" />
import { mount } from "svelte";
import ReviewAgencyContact from "../components/ReviewAgencyContact.svelte";
import ReviewAgencyRepair from "../components/ReviewAgencyRepair.svelte";
import "../css/reviewAgency.css";

window.addEventListener("DOMContentLoaded", () => {
  const dataEl = document.getElementById("review-agency-data");
  const data = dataEl ? JSON.parse(dataEl.textContent || "{}") : {};
  const csrfToken =
    document.querySelector<HTMLInputElement>("[name=csrfmiddlewaretoken]")?.value ?? "";

  const mounts = [
    { id: "review-agency-app", component: ReviewAgencyRepair },
    { id: "review-agency-contact-app", component: ReviewAgencyContact },
  ];
  for (const { id, component } of mounts) {
    const el = document.getElementById(id);
    if (!el) {
      continue;
    }
    mount(component, {
      target: el,
      props: {
        data,
        csrfToken,
        action: el.dataset.action || "",
        emailSearchUrl: el.dataset.emailSearchUrl || "",
      },
    });
  }
});
