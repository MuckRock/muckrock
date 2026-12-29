"""
Forms for Task app
"""

# Django
from django import forms

# Standard Library
import logging

# Third Party
from dal import forward
from dal_select2.widgets import ListSelect2

# MuckRock
from muckrock.accounts.models import Notification, StockResponse
from muckrock.agency.models import Agency
from muckrock.communication.forms import AddressForm
from muckrock.communication.models import Address, EmailAddress, PhoneNumber
from muckrock.communication.utils import get_email_or_fax
from muckrock.core import autocomplete
from muckrock.core.utils import generate_status_action
from muckrock.foia.codes import CODE_CHOICES, CODES
from muckrock.foia.models import STATUS
from muckrock.jurisdiction.models import Jurisdiction
from muckrock.message.email import TemplateEmail
from muckrock.portal.models import Portal
from muckrock.task.channels import REPAIR_PORTAL_TYPES, classify_address
from muckrock.task.constants import REVIEW_AGENCY_FOLLOWUP


class FlaggedTaskForm(forms.Form):
    """Simple form for acting on a FlaggedTask"""

    text = forms.CharField(
        widget=forms.Textarea(attrs={"placeholder": "Write your reply here"})
    )


class ProjectReviewTaskForm(forms.Form):
    """Simple form for acting on a FlaggedTask"""

    reply = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"placeholder": "Write your reply here"}),
    )


class ReviewAgencyTaskForm(forms.Form):
    """Simple form to allow selecting an email address or fax number"""

    email_or_fax = forms.CharField(
        label="Update email or fax on checked requests:",
        required=False,
        widget=ListSelect2(
            url="email-fax-autocomplete",
            attrs={"data-placeholder": "Search for an email address or fax number"},
        ),
    )
    update_agency_info = forms.BooleanField(
        label="Update agency's main contact info?", required=False
    )
    snail_mail = forms.BooleanField(
        label="Make snail mail the prefered communication method", required=False
    )
    resolve = forms.BooleanField(label="Resolve after updating", required=False)
    reply = forms.CharField(
        label="Reply:", required=False, widget=forms.Textarea(attrs={"rows": 5})
    )

    def clean_email_or_fax(self):
        """Validate the email_or_fax field"""
        if self.cleaned_data["email_or_fax"]:
            return get_email_or_fax(self.cleaned_data["email_or_fax"])
        else:
            return None

    def clean(self):
        """Make email_or_fax required if snail mail is not checked"""
        cleaned_data = super().clean()
        email_or_fax = cleaned_data.get("email_or_fax")
        snail_mail = cleaned_data.get("snail_mail")

        if not email_or_fax and not snail_mail:
            self.add_error("email_or_fax", "Required if snail mail is not checked")


class ChannelRepairForm(forms.Form):
    """Repair one or several of an agency's broken channels

    One submitted replacement address can be applied across requests drawn
    from several channels: the median multi channel agency has only 61% of its
    blocked requests on its biggest channel, so single channel only repair
    structurally cannot clear the backlog.
    """

    repair_via = forms.ChoiceField(
        choices=[("email", "Email"), ("portal", "Portal")],
        initial="email",
        required=False,
    )
    new_email = forms.CharField(
        label="Replacement email address",
        required=False,
        widget=ListSelect2(
            url="email-autocomplete",
            attrs={"data-placeholder": "Search for an email address"},
        ),
    )
    channel_pks = forms.CharField(required=False, widget=forms.HiddenInput)
    foia_pks = forms.CharField(required=False, widget=forms.HiddenInput)
    # A portal move otherwise only reroutes requests likely filed there already
    refile_in_portal = forms.BooleanField(required=False)
    snail_mail = forms.BooleanField(
        label="Make snail mail the preferred communication method", required=False
    )
    # Moving a channel's requests almost always finishes its task; left off,
    # the task sits open at zero blocked
    resolve = forms.BooleanField(
        label="Resolve after updating", required=False, initial=True
    )
    reply = forms.CharField(
        label="Reply:",
        required=False,
        initial=REVIEW_AGENCY_FOLLOWUP,
        widget=forms.Textarea(attrs={"rows": 5}),
    )
    # Only needed in portal mode when the agency has no portal yet
    portal_url = forms.URLField(
        label="Portal URL", required=False, max_length=255, assume_scheme="https"
    )
    portal_name = forms.CharField(label="Portal name", required=False, max_length=255)
    portal_type = forms.ChoiceField(
        label="Portal type",
        choices=[("", "---")] + REPAIR_PORTAL_TYPES,
        required=False,
    )

    def __init__(self, *args, agency=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.agency = agency

    def clean_repair_via(self):
        """Email unless portal is asked for, so older submissions still work"""
        return self.cleaned_data.get("repair_via") or "email"

    def clean_new_email(self):
        """The replacement address as an EmailAddress row"""
        return _fetch_email(self.cleaned_data["new_email"])

    def clean_channel_pks(self):
        """The channels being repaired, as EmailAddress rows"""
        return self._clean_pks("channel_pks")

    def clean_foia_pks(self):
        """The requests to repoint"""
        return self._clean_pks("foia_pks")

    def _clean_pks(self, field):
        """A comma separated pk list as integers"""
        raw = self.cleaned_data.get(field) or ""
        pks = []
        for part in raw.replace(",", " ").split():
            try:
                pks.append(int(part))
            except ValueError as exc:
                raise forms.ValidationError("Invalid selection") from exc
        return pks

    def clean(self):
        """A replacement address is required unless snail mail is chosen

        Portal classified channels are rejected outright: no replacement email
        repairs a portal notification address, so offering the swap would walk
        a staffer into a repair that is actively wrong.  Moving to a portal is
        its own mode, validated separately.
        """
        cleaned_data = super().clean()
        if cleaned_data.get("repair_via") == "portal":
            return self._clean_portal(cleaned_data)

        new_email = cleaned_data.get("new_email")
        snail_mail = cleaned_data.get("snail_mail")
        resolve = cleaned_data.get("resolve")

        if not new_email and not snail_mail and not resolve:
            self.add_error(
                "new_email",
                "Required unless snail mail is checked or you are only resolving",
            )

        channel_pks = cleaned_data.get("channel_pks") or []
        if new_email and channel_pks:
            portal_channels = [
                address
                for address in EmailAddress.objects.filter(pk__in=channel_pks)
                if classify_address(address) == "portal"
            ]
            if portal_channels:
                self.add_error(
                    "new_email",
                    "%s is a portal notification address. Switching this agency "
                    "to a portal is out of scope -- an email replacement is the "
                    "wrong repair." % ", ".join(a.email for a in portal_channels),
                )
        # The other direction is as wrong: mail to a portal notification
        # address never reaches the records office, so moving requests onto
        # one strands them
        _reject_portal_address(self, new_email)
        return cleaned_data

    def _clean_portal(self, cleaned_data):
        """The portal the selected requests move to

        The agency's own portal when it has one; otherwise one described here,
        reused when its URL is already known (URLs are unique) and built but
        not saved when it is new, so creating it stays inside the repair's
        transaction.  A portal marked Error is a bigger problem than routing,
        so the repair stops rather than resubmitting into it.
        """
        if not cleaned_data.get("foia_pks"):
            self.add_error("foia_pks", "Select at least one request to move")

        portal = self.agency.portal if self.agency is not None else None
        if portal is None:
            url = cleaned_data.get("portal_url")
            if not url:
                self.add_error("portal_url", "Required to add a portal")
                if not cleaned_data.get("portal_type"):
                    self.add_error("portal_type", "Required to add a portal")
                return cleaned_data
            portal = Portal.objects.filter(url__iexact=url).first()
            if portal is None:
                for field in ("portal_name", "portal_type"):
                    if not cleaned_data.get(field):
                        self.add_error(field, "Required to add a portal")
                portal = Portal(
                    url=url,
                    name=cleaned_data.get("portal_name"),
                    type=cleaned_data.get("portal_type"),
                )

        if portal.status == "error":
            self.add_error(
                None,
                "The portal %s is marked as an error. Find a working portal or "
                "review the agency's contact methods before moving requests to "
                "it." % portal.name,
            )
        cleaned_data["portal"] = portal
        return cleaned_data


class ContactChangeForm(forms.Form):
    """Replace an agency's primary email and/or fax, or switch it to snail mail"""

    new_email = forms.CharField(
        label="New primary email",
        required=False,
        widget=ListSelect2(
            url="email-autocomplete",
            attrs={"data-placeholder": "Search for an email address"},
        ),
    )
    new_fax = forms.CharField(label="New primary fax", required=False)
    snail_mail = forms.BooleanField(
        label="No email or fax: send requests by snail mail", required=False
    )

    def clean_new_email(self):
        """The new primary as an EmailAddress row"""
        return _fetch_email(self.cleaned_data["new_email"])

    def clean_new_fax(self):
        """The new primary fax as a PhoneNumber row"""
        value = self.cleaned_data["new_fax"].strip()
        if not value:
            return None
        fax = PhoneNumber.objects.fetch(value)
        if fax is None:
            raise forms.ValidationError("Enter a valid fax number")
        return fax

    def clean(self):
        """An email, a fax or both; or else snail mail alone"""
        cleaned_data = super().clean()
        new_email = cleaned_data.get("new_email")
        new_fax = cleaned_data.get("new_fax")
        snail_mail = cleaned_data.get("snail_mail")
        if snail_mail and (new_email or new_fax):
            self.add_error(
                None,
                "Leave the email and fax blank to switch the agency to snail mail",
            )
        elif (
            not snail_mail
            and not new_email
            and not new_fax
            and not {"new_email", "new_fax"} & set(self.errors)
        ):
            self.add_error(None, "Enter a new email or fax, or check snail mail")
        _reject_portal_address(self, new_email)
        return cleaned_data


def _fetch_email(value):
    """Resolve an address through fetch() so no case variant is created

    A staffer typing FOIA@Agency.gov must land on the same row as
    foia@agency.gov rather than minting a fresh variant of one mailbox.
    """
    if not value:
        return None
    address = EmailAddress.objects.fetch(value)
    if address is None:
        raise forms.ValidationError("Enter a valid email address")
    return address


def _reject_portal_address(form, address):
    """Mail to a portal notification address never reaches the records office"""
    if address and classify_address(address) == "portal":
        form.add_error(
            "new_email",
            "%s is a portal notification address. Mail sent to it does not "
            "reach the agency -- choose the agency's own mailbox." % address.email,
        )


class ResponseTaskForm(forms.Form):
    """Simple form for acting on a ResponseTask"""

    move = forms.CharField(required=False)
    tracking_number = forms.CharField(required=False)
    price = forms.DecimalField(required=False)
    date_estimate = forms.DateField(
        label="Estimated completion date",
        required=False,
        widget=forms.DateInput(format="%m/%d/%Y", attrs={"placeholder": "mm/dd/yyyy"}),
        input_formats=[
            "%Y-%m-%d",  # '2006-10-25'
            "%m/%d/%Y",  # '10/25/2006'
            "%m/%d/%y",  # '10/25/06'
            "%b %d %Y",  # 'Oct 25 2006'
            "%b %d, %Y",  # 'Oct 25, 2006'
            "%d %b %Y",  # '25 Oct 2006'
            "%d %b, %Y",  # '25 Oct, 2006'
            "%B %d %Y",  # 'October 25 2006'
            "%B %d, %Y",  # 'October 25, 2006'
            "%d %B %Y",  # '25 October 2006'
            "%d %B, %Y",
        ],  # '25 October, 2006'
    )
    status = forms.ChoiceField(choices=STATUS)
    code = forms.ChoiceField(choices=CODE_CHOICES)
    set_foia = forms.BooleanField(
        label="Set request status", initial=True, required=False
    )
    proxy = forms.BooleanField(required=False, widget=forms.HiddenInput())

    # allows disabling of scan checking in subclasses
    check_scans = True

    def __init__(self, *args, **kwargs):
        # Safely pop 'task' only if check_scans is True, otherwise set to None
        task = kwargs.pop("task") if getattr(self, "check_scans", False) else None

        # Call the parent constructor, we have to do this after because
        # the base constructor can't handle task
        super().__init__(*args, **kwargs)

        # Adjust fields based on task and check_scans
        if task is not None:
            if task.scan:
                del self.fields["status"]
            else:
                del self.fields["code"]
        else:
            del self.fields["code"]

    def clean_move(self):
        """Splits a comma separated string into an array"""
        move_string = self.cleaned_data["move"]
        if not move_string:
            return []
        move_list = move_string.split(",")
        for string in move_list:
            string = string.strip()
        return move_list

    def process_form(self, task, user):
        """Handle the form for the task"""
        cleaned_data = self.cleaned_data
        # move is executed first, so that the status and tracking
        # operations are applied to the correct FOIA request
        comms = [task.communication]
        error_msgs = []
        action_taken = False

        steps = [
            (
                cleaned_data.get("status"),
                lambda s: self.set_status(s, cleaned_data["set_foia"], comms),
                "You tried to set the request to an invalid status.",
            ),
            (
                cleaned_data.get("code"),
                lambda c: self.set_code(c, cleaned_data["set_foia"], comms),
                "You tried to set the request to an invalid code.",
            ),
            (
                cleaned_data["tracking_number"],
                lambda t: self.set_tracking_id(t, comms),
                "You tried to set an invalid tracking id. "
                "Just use a string of characters.",
            ),
            (
                cleaned_data["date_estimate"],
                lambda d: self.set_date_estimate(d, comms),
                "You tried to set the request to an invalid date.",
            ),
            (
                cleaned_data["price"],
                lambda p: self.set_price(p, comms),
                "You tried to set a non-numeric price.",
            ),
        ]

        if cleaned_data["move"]:
            action_taken = True
            try:
                comms = self.move_communication(
                    task.communication, cleaned_data["move"], user
                )
            except ValueError:
                error_msgs.append("No valid destination for moving the request.")

        for value, func, error_msg in steps:
            if value:
                action_taken = True
                try:
                    func(value)
                except ValueError:
                    error_msgs.append(error_msg)

        if cleaned_data["proxy"]:
            action_taken = True
            self.proxy_reject(comms)

        return (action_taken, error_msgs)

    def move_communication(self, communication, foia_pks, user):
        """Moves the associated communication to a new request"""
        return communication.move(foia_pks, user)

    def set_tracking_id(self, tracking_id, comms):
        """Sets the tracking ID of the communication's request"""
        if not isinstance(tracking_id, str):
            raise ValueError("Tracking ID should be a unicode string.")
        for comm in comms:
            if not comm.foia:
                raise ValueError("The task communication is an orphan.")
            foia = comm.foia
            foia.add_tracking_id(tracking_id)
            foia.save(comment="response task tracking id")

    def set_status(self, status, set_foia, comms, title=None, body=None):
        """Sets status of comm and foia"""
        # check that status is valid
        if status is not None and status not in [
            status_set[0] for status_set in STATUS
        ]:
            raise ValueError("Invalid status.")
        for comm in comms:
            # save comm first
            if status is not None:
                comm.status = status
            if body is not None:
                comm.communication = body
            if title is not None and comm.files.count() == 1:
                comm.files.update(title=title)
            comm.save()
            # save foia next, unless just updating comm status
            if set_foia:
                foia = comm.foia
                if status is not None:
                    foia.status = status
                if status in [
                    "rejected",
                    "no_docs",
                    "done",
                    "abandoned",
                    "consolidated",
                ]:
                    foia.datetime_done = comm.datetime
                foia.update()
                foia.save(comment="response task status")
                logging.info('Request #%d status changed to "%s"', foia.id, status)
                action = generate_status_action(foia)
                foia.notify(action)
                # Mark generic '<Agency> sent a communication to <FOIARequest> as read.'
                # https://github.com/MuckRock/muckrock/issues/1003
                generic_notifications = (
                    Notification.objects.for_object(foia)
                    .get_unread()
                    .filter(action__verb="sent a communication")
                )
                for generic_notification in generic_notifications:
                    generic_notification.mark_read()

    def set_code(self, code, set_foia, comms):
        """Sets status of comm and foia based on scan code"""
        # check that code is valid
        if code not in CODES:
            raise ValueError("Invalid code.")
        title, status, body = CODES[code]
        self.set_status(status, set_foia, comms, title=title, body=body)

        if code == "REJ-P":
            for comm in comms:
                comm.foia.proxy_reject()

    def set_price(self, price, comms):
        """Sets the price of the communication's request"""
        price = float(price)
        for comm in comms:
            if not comm.foia:
                raise ValueError("This tasks's communication is an orphan.")
            foia = comm.foia
            foia.price = price
            foia.save(comment="response task price")

    def set_date_estimate(self, date_estimate, comms):
        """Sets the estimated completion date of the communication's request."""
        for comm in comms:
            foia = comm.foia
            foia.date_estimate = date_estimate
            foia.update()
            foia.save(comment="response task date estimate")
            logging.info("Estimated completion date set to %s", date_estimate)

    def proxy_reject(self, comms):
        """Special handling for a proxy reject"""
        for comm in comms:
            comm.status = "rejected"
            comm.save()
            foia = comm.foia
            foia.status = "rejected"
            foia.proxy_reject()
            foia.update()
            foia.save(comment="response task proxy reject")
            action = generate_status_action(foia)
            foia.notify(action)


class IncomingPortalForm(ResponseTaskForm):
    """Form for incoming portal tasks, based on the response task form"""

    keep_hidden = forms.BooleanField(required=False)
    word_to_pass = forms.CharField(label="Password", max_length=20, required=False)
    communication = forms.CharField(widget=forms.Textarea(), required=False)

    # skip checking the task for if it is a scan (only applicable to response tasks)
    check_scans = False


class ReplaceNewAgencyForm(forms.Form):
    """Form for rejecting and replacing a new agency"""

    replace_jurisdiction = forms.ModelChoiceField(
        queryset=Jurisdiction.objects.filter(hidden=False),
        widget=autocomplete.ModelSelect2(
            url="jurisdiction-autocomplete",
            attrs={"data-placeholder": "Search for jurisdiction"},
        ),
    )
    replace_agency = forms.ModelChoiceField(
        label="Move this agency's requests to:",
        queryset=Agency.objects.filter(status="approved"),
        widget=autocomplete.ModelSelect2(
            url="agency-autocomplete",
            forward=(forward.Field("replace_jurisdiction", "jurisdiction"),),
            attrs={"data-placeholder": "Search agencies"},
        ),
    )

    text = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 6}),
        label="Rejection message",
        required=False,
    )
    stock_response = forms.ModelChoiceField(
        queryset=StockResponse.objects.filter(type="agency"),
        to_field_name="text",
        required=False,
    )

    def send_message(self, agency):
        """Send the rejection message to the user"""
        context = {
            "text": self.cleaned_data["text"],
        }
        email = TemplateEmail(
            user=agency.user,
            extra_context=context,
            subject="Agency Rejected",
            text_template="message/notification/contact_user.txt",
            html_template="message/notification/contact_user.html",
        )
        email.send(fail_silently=False)


class BulkNewAgencyTaskForm(forms.Form):
    """Form for creating blank new agencies"""

    name = forms.CharField(max_length=255)
    jurisdiction = forms.ModelChoiceField(
        queryset=Jurisdiction.objects.filter(hidden=False),
        widget=autocomplete.ModelSelect2(
            url="jurisdiction-autocomplete",
            attrs={"data-placeholder": "Search for jurisdiction", "data-width": "30%"},
        ),
    )


class MultiRequestRejectionForm(forms.Form):
    """Form for contacting the owner of a request about a multirequest rejection"""

    text = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 6}),
        label="Rejection message",
        required=False,
    )
    stock_response = forms.ModelChoiceField(
        queryset=StockResponse.objects.filter(type="multi"),
        to_field_name="text",
        required=False,
    )

    def send_message(self, composer):
        """Notify the composer's owner that their multirequest was rejected"""
        email = TemplateEmail(
            user=composer.user,
            extra_context={
                "text": self.cleaned_data.get("text", ""),
                "composer_url": composer.get_absolute_url(),
            },
            subject="Multirequest Rejected",
            text_template="message/notification/multirequest_rejected.txt",
            html_template="message/notification/multirequest_rejected.html",
        )
        email.send(fail_silently=False)


class PaymentInfoTaskForm(AddressForm):
    """Form for either an address to mail a check to, or a portal payment URL"""

    portal_payment_url = forms.URLField(required=False)

    class Meta:
        model = Address
        fields = [
            "portal_payment_url",
            "agency_override",
            "attn_override",
            "street",
            "suite",
            "city",
            "state",
            "zip_code",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = False

    def clean(self):
        """Require either a payment URL or a valid address"""
        cleaned_data = super().clean()
        if cleaned_data.get("portal_payment_url"):
            return

        required_address_fields = ["street", "city", "state", "zip_code"]
        if not all(cleaned_data.get(f) for f in required_address_fields):
            self.add_error(
                "portal_payment_url",
                "Either a portal payment URL must be specified, or a valid address "
                "including a street, city, state and zip code must be specified.",
            )


BulkNewAgencyTaskFormSet = forms.formset_factory(BulkNewAgencyTaskForm, extra=10)
