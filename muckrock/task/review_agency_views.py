# -*- coding: utf-8 -*-
"""
The review agency detail view

One URL for one agency's whole channel roster.  Lives in its own module rather
than in views.py: this is the surface the channel work is built around, and
views.py is already at the size limit.
"""

# Django
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.generic import DetailView

# MuckRock
from muckrock.agency.models import Agency
from muckrock.communication.models import EmailAddress, FaxError
from muckrock.core.views import class_view_decorator
from muckrock.foia.models import FOIARequest
from muckrock.task.channels import agency_channels, agency_rollup, serialize_channels
from muckrock.task.forms import ChannelRepairForm, ContactChangeForm
from muckrock.task.models import PortalTask, ReviewAgencyTask


@class_view_decorator(user_passes_test(lambda u: u.is_staff))
class ReviewAgencyDetailView(DetailView):
    """Triage and repair all of one agency's communication channels

    A real URL rather than an inline AJAX panel: shareable, back button works,
    and heavy work does not push the queue off screen.  Today's inline panel is
    an artifact of the original implementation, not a requirement.

    Sized for 1-2 channels (the 81.7% majority and p90), comfortable to 5
    (p99), and still usable at 23 (the FBI).
    """

    model = Agency
    context_object_name = "agency"
    template_name = "task/review_agency_detail.html"

    def get_queryset(self):
        """The agency plus what the header needs"""
        return Agency.objects.select_related("jurisdiction", "portal")

    def get_context_data(self, **kwargs):
        """The channel roster, the scorecard, and the Svelte payload"""
        context = super().get_context_data(**kwargs)
        agency = self.object

        channels = agency_channels(agency)
        context["channels"] = channels
        context.update(agency_rollup(agency, channels=channels))

        # Behind a disclosure at the top of the page -- close at hand for
        # finding or asking after new contact info, without crowding out what
        # is actually broken.
        # Not Agency.email, which skips broken addresses -- and a broken
        # primary is usually why the agency is here.
        primary_emails = list(
            agency.agencyemail_set.filter(
                request_type="primary", email_type="to"
            ).select_related("email")
        )
        # Every roster address is already a channel, with its error decoded
        channels_by_address = {channel.address.pk: channel for channel in channels}
        for link in primary_emails:
            channel = channels_by_address.get(link.email_id)
            link.error_summary = _error_summary(
                channel and channel.last_error_message,
                channel and channel.last_error,
            )
        context["primary_emails"] = primary_emails
        context["primary_broken"] = any(
            link.email.status == "error" for link in primary_emails
        )

        agency_phones = list(agency.agencyphone_set.select_related("phone"))
        fax_errors = _latest_fax_errors([link.phone_id for link in agency_phones])
        for link in agency_phones:
            error = fax_errors.get(link.phone_id)
            link.error_summary = _error_summary(
                error and (error.error_code or error.error_type),
                error and error.datetime,
            )
        context["faxes"] = [link for link in agency_phones if link.phone.type == "fax"]
        context["primary_faxes"] = [
            link for link in context["faxes"] if link.request_type == "primary"
        ]
        context["primary_fax_works"] = any(
            link.phone.status == "good" for link in context["primary_faxes"]
        )
        context["phones"] = [
            link for link in agency_phones if link.phone.type == "phone"
        ]
        # Only the addresses requests go to are worth listing; the rest are
        # counted, with the full roster a click away in the admin
        agency_addresses = list(agency.agencyaddress_set.select_related("address"))
        context["addresses"] = [
            link
            for link in agency_addresses
            if link.request_type in ("primary", "appeal")
        ]
        context["other_address_count"] = len(agency_addresses) - len(
            context["addresses"]
        )

        context["open_tasks"] = ReviewAgencyTask.objects.filter(
            agency=agency, resolved=False
        ).select_related("email")
        context["repair_form"] = kwargs.get("repair_form") or ChannelRepairForm()
        context["contact_form"] = kwargs.get("contact_form") or ContactChangeForm()
        context["channels_json"] = serialize_channels(agency, channels)
        return context

    def post(self, request, *args, **kwargs):
        """Change the agency's contact info, or repair its channels"""
        self.object = self.get_object()
        if "contact" in request.POST:
            return self._change_contact(request)
        return self._repair(request)

    def _invalid(self, request, form, form_name):
        """Re-render the page with the form's errors as messages"""
        for field, errors in form.errors.items():
            label = form.fields[field].label if field in form.fields else None
            for error in errors:
                messages.error(request, f"{label}: {error}" if label else error)
        context = self.get_context_data(object=self.object, **{form_name: form})
        return self.render_to_response(context)

    def _change_contact(self, request):
        """Replace the primary contact without touching any request"""
        form = ContactChangeForm(request.POST)
        if not form.is_valid():
            return self._invalid(request, form, "contact_form")
        repair = ReviewAgencyTask.change_contact(
            self.object,
            request.user,
            new_email=form.cleaned_data["new_email"],
            new_fax=form.cleaned_data["new_fax"],
            snail=form.cleaned_data["snail_mail"],
        )
        # One message, so a broken fax reads as saved-with-a-caveat rather
        # than as a second message that seems to refuse the change
        fax_broken = (
            repair is not None
            and repair.new_fax is not None
            and repair.new_fax.status == "error"
        )
        add_message = messages.warning if fax_broken else messages.success
        add_message(request, _contact_message(self.object, repair))
        # Back here rather than to the queue: resending the requests on the
        # old address is usually the next step
        return redirect(reverse("review-agency-detail", kwargs={"pk": self.object.pk}))

    def _repair(self, request):
        """Move one or several channels' requests, and send their follow-ups"""
        form = ChannelRepairForm(request.POST, agency=self.object)
        if not form.is_valid():
            return self._invalid(request, form, "repair_form")

        channels = list(
            EmailAddress.objects.filter(pk__in=form.cleaned_data["channel_pks"])
        )
        foias = list(
            FOIARequest.objects.filter(
                pk__in=form.cleaned_data["foia_pks"]
            ).select_related("email")
        )
        # Read before the repair repoints them, and from the selection rather
        # than the tasks matched: a channel covered by the agency level task
        # has no task of its own
        old_emails = sorted(
            {channel.email for channel in channels}
            or {foia.email.email for foia in foias if foia.email}
        )

        # A known portal the agency is not using yet: matched by URL, so a
        # mistyped one can attach another agency's portal without a word
        portal = form.cleaned_data.get("portal")
        reused_portal = (
            portal is not None
            and portal.pk is not None
            and portal.pk != self.object.portal_id
        )
        # Open Portal Tasks on these requests already, so the summary counts
        # only the work this repair queued
        existing_portal_tasks = set(
            PortalTask.objects.filter(
                communication__foia__in=foias, resolved=False
            ).values_list("pk", flat=True)
        )
        tasks, skipped, rerouted, repair = ReviewAgencyTask.repair_channels(
            agency=self.object,
            user=request.user,
            new_email=form.cleaned_data["new_email"],
            channels=channels,
            foias=foias,
            snail=form.cleaned_data["snail_mail"],
            resolve=form.cleaned_data["resolve"],
            reply=form.cleaned_data["reply"],
            portal=form.cleaned_data.get("portal"),
            refile_in_portal=form.cleaned_data["refile_in_portal"],
        )
        messages.success(
            request,
            _repair_message(
                self.object,
                form.cleaned_data,
                foias,
                old_emails,
                tasks,
                recorded=repair is not None,
                skipped=skipped,
                rerouted=rerouted,
                existing_portal_tasks=existing_portal_tasks,
                reused_portal_users=(
                    portal.agencies.exclude(pk=self.object.pk).count()
                    if reused_portal
                    else None
                ),
            ),
        )
        # Back to the queue, scoped to this agency, where its new blocked total
        # shows whether anything is left before the task can be resolved.
        # Once every task is resolved that view would be empty, so the whole
        # queue it is.
        queue_url = reverse("review-agency-task-list")
        if ReviewAgencyTask.objects.filter(agency=self.object, resolved=False).exists():
            queue_url += "?agency=%d" % self.object.pk
        return redirect(queue_url)


def _plural(count, word):
    """'1 request', '2 requests'"""
    return "%d %s%s" % (count, word, "" if count == 1 else "s")


def _repair_message(
    agency,
    data,
    foias,
    old_emails,
    tasks,
    *,
    recorded=True,
    skipped=(),
    rerouted=(),
    existing_portal_tasks=(),
    reused_portal_users=None,
):
    """What a repair did, and what it left for the staffer to do

    Each part of the submission gets a clause, including the ones that did
    nothing -- a resolve with no replacement address is easy to submit by
    accident now resolve starts checked.  A task the repair touched but left
    open is named, since it no longer stands out in the queue on its own.
    A request a portal move skipped is still on its channel, so it is not
    counted as rerouted; it is named last, as what is left to do.
    """
    # pylint: disable=too-many-arguments,too-many-branches
    if not recorded:
        # Otherwise it reads as a repair, and the channels still listed as
        # broken in the queue look like it failed
        if skipped:
            return "%s: Nothing changed. %s" % (agency.name, _skipped_note(skipped))
        return (
            "%s: Nothing changed. No requests were rerouted and no task was resolved."
            % agency.name
        )

    foias = [foia for foia in foias if foia not in skipped]
    parts = []
    portal = data.get("portal")
    if portal or data["new_email"] or data["snail_mail"]:
        channels = _plural(len(old_emails), "channel")
        if 0 < len(old_emails) <= 3:
            channels += " (%s)" % ", ".join(old_emails)
        parts.append(
            "Rerouted %s on %s to %s."
            % (_plural(len(foias), "request"), channels, _repair_target(data))
        )
        if portal:
            if reused_portal_users is not None:
                parts.append(_reused_portal_note(portal, reused_portal_users))
            parts.append(_portal_summary(foias, existing_portal_tasks))
            if rerouted:
                parts.append(
                    "%s already in the portal %s not filed again."
                    % (
                        _plural(len(rerouted), "request"),
                        "was" if len(rerouted) == 1 else "were",
                    )
                )
    else:
        parts.append("No contact change.")

    if data["reply"] and foias and (data["new_email"] or data["snail_mail"]):
        parts.append("Follow-up queued for %s." % _plural(len(foias), "request"))
    else:
        parts.append("No follow-up sent.")

    resolved = [task for task in tasks if task.resolved]
    if resolved:
        parts.append("Resolved %s." % _plural(len(resolved), "task"))
    still_open = [
        "#%d (%s)" % (task.pk, task.email.email if task.email else "agency-level")
        for task in tasks
        if not task.resolved
    ]
    if len(still_open) == 1:
        parts.append("Task %s is still open." % still_open[0])
    elif still_open:
        parts.append(
            "%d tasks are still open: %s." % (len(still_open), ", ".join(still_open))
        )
    if skipped:
        parts.append(_skipped_note(skipped))
    return "%s: %s" % (agency.name, " ".join(parts))


def _contact_message(agency, repair):
    """What a contact change did, and that it left the requests alone"""
    if repair is None:
        return "%s: Nothing changed. That is already the agency's contact." % (
            agency.name
        )
    before = repair.before
    if repair.snail_mail:
        changes = ["Requests now go by snail mail"]
    else:
        changes = []
        if repair.new_email is not None:
            changes.append(
                "Primary email is now %s (was %s)"
                % (repair.new_email.email, _or_none(before["primary_emails"]))
            )
        if repair.new_fax is not None:
            change = "Primary fax is now %s (was %s)" % (
                repair.new_fax.number.as_national,
                _or_none(before["primary_faxes"]),
            )
            if repair.new_fax.status == "error":
                change += (
                    ", but it is flagged as broken, so requests will not be "
                    "faxed to it until its error is cleared in the admin"
                )
            changes.append(change)
    return "%s: Saved. %s. No requests were moved or resent; resend them below." % (
        agency.name,
        ". ".join(changes),
    )


def _or_none(values):
    """A list of addresses for a message"""
    return ", ".join(values) if values else "none"


def _skipped_note(skipped):
    """Which requests a portal move left on each broken channel, and what to do"""
    by_channel = {}
    for foia in skipped:
        email = foia.email.email if foia.email else "no email"
        by_channel.setdefault(email, []).append("#%d" % foia.pk)
    pronoun = "it" if len(skipped) == 1 else "them"
    return (
        "Not moved: %s with no filed request to resend, still on %s: %s. "
        "Reroute %s by email or snail mail, or close %s."
        % (
            _plural(len(skipped), "request"),
            "the broken channel" if len(by_channel) == 1 else "the broken channels",
            "; ".join(
                "%s (%s)" % (email, ", ".join(pks))
                for email, pks in sorted(by_channel.items())
            ),
            pronoun,
            pronoun,
        )
    )


def _repair_target(data):
    """Where a repair sent the requests"""
    if data.get("portal"):
        return data["portal"].name
    if data["new_email"]:
        return data["new_email"].email
    return "snail mail"


def _reused_portal_note(portal, other_agencies):
    """Which known portal a repair attached, and who else uses it"""
    if not other_agencies:
        return "Attached the existing portal %s." % portal.name
    return "Attached the existing portal %s, also used by %d other %s." % (
        portal.name,
        other_agencies,
        "agency" if other_agencies == 1 else "agencies",
    )


def _portal_summary(foias, existing_portal_tasks=()):
    """How much portal work a move just queued, counted from what was made"""
    count = (
        PortalTask.objects.filter(communication__foia__in=foias, resolved=False)
        .exclude(pk__in=existing_portal_tasks)
        .count()
    )
    return "%s to file." % _plural(count, "Portal Task")


def _error_summary(message, when):
    """What an Error chip says on hover: what failed, and when"""
    if not when:
        return message or "Flagged as an error, no failure on record"
    return "%s — last failed %s" % (
        message or "Failed",
        date_format(timezone.localtime(when), "M j, Y"),
    )


def _latest_fax_errors(phone_ids):
    """The newest fax error per number, in one query"""
    errors = (
        FaxError.objects.filter(recipient_id__in=phone_ids)
        .order_by("recipient_id", "-datetime")
        .distinct("recipient_id")
    )
    return {error.recipient_id: error for error in errors}
