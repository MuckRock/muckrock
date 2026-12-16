"""
Models for the Task application
"""

# Django
from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.db import models, transaction
from django.db.models import Case, Count, Max, Q, When
from django.db.models.functions import Cast, Now
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.functional import cached_property
from django.utils.html import linebreaks, urlize

# Standard Library
import copy
import logging
from collections import Counter
from datetime import date
from itertools import groupby

# Third Party
from taggit.managers import TaggableManager

# MuckRock
from muckrock.communication.models import Check, EmailAddress, PhoneNumber
from muckrock.core.forms import TagManagerForm
from muckrock.core.models import ExtractDay
from muckrock.core.sanitize import clean_html
from muckrock.core.utils import create_zendesk_ticket, zoho_get, zoho_post
from muckrock.foia.models import STATUS, FOIATemplate
from muckrock.jurisdiction.models import Jurisdiction
from muckrock.message.email import TemplateEmail
from muckrock.message.tasks import support
from muckrock.portal.models import PORTAL_TYPES
from muckrock.tags.models import TaggedItemBase
from muckrock.task.channels import Channel, classify_address
from muckrock.task.constants import (
    FLAG_CATEGORIES,
    PORTAL_CATEGORIES,
    SNAIL_MAIL_CATEGORIES,
)
from muckrock.task.querysets import (
    CrowdfundTaskQuerySet,
    FlaggedTaskQuerySet,
    MultiRequestTaskQuerySet,
    NewAgencyTaskQuerySet,
    NewPortalTaskQuerySet,
    OrphanTaskQuerySet,
    PaymentInfoTaskQuerySet,
    PortalTaskQuerySet,
    ProjectReviewTaskQuerySet,
    ResponseTaskQuerySet,
    ReviewAgencyTaskQuerySet,
    SnailMailTaskQuerySet,
    StatusChangeTaskQuerySet,
    TaskQuerySet,
)

logger = logging.getLogger(__name__)

# pylint: disable=too-many-lines

MR_NUMBER_FIELD = 1500004565182


class Task(models.Model):
    """A base task model for fields common to all tasks"""

    date_created = models.DateTimeField(auto_now_add=True)
    date_done = models.DateTimeField(blank=True, null=True)
    date_deferred = models.DateField(blank=True, null=True)
    resolved = models.BooleanField(default=False, db_index=True)
    assigned = models.ForeignKey(
        User,
        blank=True,
        null=True,
        related_name="assigned_tasks",
        on_delete=models.PROTECT,
    )
    resolved_by = models.ForeignKey(
        User,
        blank=True,
        null=True,
        related_name="resolved_tasks",
        on_delete=models.PROTECT,
    )
    form_data = models.JSONField(blank=True, null=True)
    zendesk_ticket_id = models.IntegerField(blank=True, null=True)
    tags = TaggableManager(through=TaggedItemBase, blank=True)
    note = models.TextField(blank=True)

    objects = TaskQuerySet.as_manager()

    class Meta:
        ordering = ["date_created"]

    def __str__(self):
        return "Task"

    def resolve(self, user=None, form_data=None):
        """Resolve the task"""
        self.resolved = True
        self.resolved_by = user
        self.date_done = timezone.now()
        if form_data is not None:
            self.form_data = form_data
        self.save()
        logging.info("User %s resolved task %s", user, self.pk)

    def days_old(self):
        """How many days since the task was created"""
        return (timezone.now() - self.date_created).days

    def defer(self, date_deferred):
        """Defer the task to the given date"""
        self.date_deferred = date_deferred
        self.save()

    def check_permission(self, user):
        """Check if a user has permission to manage this task"""
        # by default, only staff can manage requests
        # some tasks will override this to allow the foia owner to manage as well
        return user.is_staff

    def create_zendesk_ticket(self, note, email):
        description = (
            f"Ticket link: {settings.MUCKROCK_URL}{self.get_absolute_url()}\n\n"
            f"Ticket created by: {email}\n\n"
            f"Note: {note}\n\n"
            f"{self.get_ticket_info()}"
        )
        self.zendesk_ticket_id = create_zendesk_ticket(
            subject=self.__class__.__name__,
            description=description,
            tags=["tasks"],
            requester_data={"name": "MuckRock Task"},
        )
        self.save()
        return self.zendesk_ticket_id

    def get_ticket_info(self):
        """For subclasses to specify additional ticket info"""
        return ""

    def tag_form(self):
        return TagManagerForm(
            initial={"tags": self.tags.all()},
            prefix=f"task-{self.pk}",
            required=False,
        )


class OrphanTask(Task):
    """A communication that needs to be approved before showing it on the site"""

    type = "OrphanTask"
    reasons = (
        ("bs", "Bad Sender"),
        ("ib", "Incoming Blocked"),
        ("ia", "Invalid Address"),
    )
    reason = models.CharField(max_length=2, choices=reasons)
    communication = models.ForeignKey(
        "foia.FOIACommunication", on_delete=models.PROTECT
    )
    address = models.CharField(max_length=255)

    objects = OrphanTaskQuerySet.as_manager()
    template_name = "task/orphan.html"

    def __str__(self):
        return "Orphan Task"

    def display(self):
        """Display something useful and identifing"""
        return "{}: {}".format(self.get_reason_display(), self.address)

    def get_absolute_url(self):
        return reverse("orphan-task", kwargs={"pk": self.pk})

    def move(self, foia_pks, user):
        """Moves the comm and creates a ResponseTask for it"""
        moved_comms = self.communication.move(foia_pks, user)
        for moved_comm in moved_comms:
            ResponseTask.objects.create(
                communication=moved_comm, created_from_orphan=True
            )
            moved_comm.make_sender_primary_contact()

    def reject(self, blacklist=False):
        """If blacklist is true, should blacklist the sender's domain."""
        if blacklist:
            self.blacklist()

    def get_sender_domain(self):
        """Gets the domain of the sender's email address."""
        try:
            return self.communication.emails.all()[0].from_email.domain
        except (IndexError, AttributeError):
            return None

    def blacklist(self):
        """Adds the communication's sender's domain to the email blacklist."""
        domain = self.get_sender_domain()
        if domain is None:
            return
        try:
            blacklist, _ = BlacklistDomain.objects.get_or_create(domain=domain)
        except BlacklistDomain.MultipleObjectsReturned:
            blacklist = BlacklistDomain.objects.filter(domain=domain).first()
        blacklist.resolve_matches()

    def get_ticket_info(self):
        """For task specific ticket info"""
        return f"Orphan Task\nSubject: {self.communication.subject}"


class PaymentInfoTask(Task):
    """Pull who to make the payment to"""

    type = "PaymentInfoTask"
    foia = models.ForeignKey("foia.FOIARequest", on_delete=models.PROTECT)
    amount = models.DecimalField(default=0.00, max_digits=8, decimal_places=2)
    user = models.ForeignKey(User, on_delete=models.PROTECT)

    objects = PaymentInfoTaskQuerySet.as_manager()

    def __str__(self):
        return "Payment Info Task"

    def get_absolute_url(self):
        return reverse("payment-info-task", kwargs={"pk": self.pk})

    def check_permission(self, user):
        """Check if a user has permission to manage this task"""
        return self.foia.has_perm(user, "tasks")

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"Payment Info Task\nFOIA: {self.foia}\n"
            f"{settings.MUCKROCK_URL}{self.foia.get_absolute_url()}"
        )


class SnailMailTask(Task):
    """A communication that needs to be snail mailed"""

    type = "SnailMailTask"
    category = models.CharField(max_length=1, choices=SNAIL_MAIL_CATEGORIES)
    communication = models.ForeignKey(
        "foia.FOIACommunication", on_delete=models.PROTECT
    )
    user = models.ForeignKey(User, blank=True, null=True, on_delete=models.PROTECT)
    amount = models.DecimalField(default=0.00, max_digits=8, decimal_places=2)
    switch = models.BooleanField(
        default=False,
        help_text="Designates we have switched to sending to this address "
        "from another form of communication due to some sort of error.  A "
        "note should be included in the communication with an explanation.",
    )
    reason = models.CharField(
        max_length=6,
        choices=(
            ("auto", "Automatic Lob sending was disabled"),
            ("addr", "FOIA had no address"),
            ("badadd", "Address field too long for Lob"),
            ("appeal", "This is an appeal"),
            ("pay", "This is a payment"),
            ("limit", "Over the payment limit"),
            ("pdf", "There was an error processing the PDF"),
            ("page", "The PDF was over the page limit"),
            ("attm", "There was an error processing an attachment"),
            ("lob", "There was an error sending via Lob"),
        ),
        help_text="Reason the snail mail task was created instead of "
        "auto sending via lob",
        blank=True,
    )
    error_msg = models.CharField(
        max_length=255, blank=True, help_text="The error message returned by lob"
    )

    objects = SnailMailTaskQuerySet.as_manager()

    def __str__(self):
        return "Snail Mail Task"

    def display(self):
        """Display something useful and identifing"""
        return "{}: {}".format(
            self.get_category_display(), self.communication.foia.title
        )

    def get_absolute_url(self):
        return reverse("snail-mail-task", kwargs={"pk": self.pk})

    def set_status(self, status):
        """Set the status of the comm and FOIA affiliated with this task"""
        comm = self.communication
        comm.status = status
        comm.save()
        comm.foia.status = status
        comm.foia.save(comment="snail mail task")
        comm.foia.update()

    def update_text(self, new_text):
        """Sets the body text of the communication"""
        comm = self.communication
        comm.communication = new_text
        comm.save()

    def record_check(self, number, user):
        """Records the check to a note on the request"""
        check = Check.objects.create(
            number=number,
            agency=self.communication.foia.agency,
            amount=self.amount,
            communication=self.communication,
            user=user,
        )
        check.send_email()

    def check_permission(self, user):
        """Check if a user has permission to manage this task"""
        return self.communication.foia.has_perm(user, "tasks")

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"Snail Mail Task\nFOIA: {self.communication.foia}\n"
            f"{settings.MUCKROCK_URL}{self.communication.foia.get_absolute_url()}"
        )


class ReviewAgencyTask(Task):
    """An agency has had one of its forms of communication have an error
    and new contact information is required"""

    type = "ReviewAgencyTask"
    sources = (
        ("staff", "Staff Review"),
        ("stale", "Stale Request"),
        ("email", "Bad Email"),
        ("fax", "Bad Fax"),
    )
    agency = models.ForeignKey("agency.Agency", on_delete=models.PROTECT)
    source = models.CharField(max_length=5, choices=sources, blank=True, null=True)
    # The specific broken channel this task is about.  Null for the staff and
    # stale sources, which are genuinely about the agency.
    email = models.ForeignKey(
        "communication.EmailAddress",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="review_tasks",
    )

    objects = ReviewAgencyTaskQuerySet.as_manager()

    def __str__(self):
        return "Review Agency Task"

    def get_absolute_url(self):
        return reverse("review-agency-task", kwargs={"pk": self.pk})

    @cached_property
    def channel(self):
        """The broken channel this task is about, as a Channel

        Built from the annotations that annotate_channel() and
        annotate_blocked() put on the queryset, so a queue row costs no
        queries of its own.  Returns None for the staff and stale sources,
        which have no channel.
        """
        if self.email is None:
            return None

        last_error_reason = getattr(self, "channel_last_error_reason", "") or ""
        return Channel(
            address=self.email,
            blocked_count=getattr(self, "blocked_count", 0) or 0,
            is_primary=bool(getattr(self, "channel_is_primary", False)),
            classification=classify_address(self.email, last_error_reason),
            has_error=self.email.status == "error",
            last_error=getattr(self, "channel_last_error", None),
            last_error_code=getattr(self, "channel_last_error_code", "") or "",
            last_error_reason=last_error_reason,
            last_confirm=getattr(self, "channel_last_confirm", None),
            error_count=getattr(self, "channel_error_count", 0) or 0,
        )

    def get_review_data(self):
        """Get all the data on all open requests for the agency"""
        review_data = []

        primary = {}
        primary["email"] = self.agency.agencyemail_set.filter(request_type="primary")
        primary["fax"] = self.agency.agencyphone_set.filter(request_type="primary")

        def is_primary(email_or_fax, addr):
            if email_or_fax == "email":
                return addr in [e.email for e in primary["email"]]
            elif email_or_fax == "fax":
                return addr in [f.phone for f in primary["fax"]]
            return False

        def get_data(email_or_fax):
            """Helper function to get email or fax data"""
            if email_or_fax == "email":
                address_model = EmailAddress
                confirm_rel = "to_emails"
                error_fields = [
                    "email",
                    "datetime",
                    "recipient",
                    "code",
                    "error",
                    "event",
                    "reason",
                ]
            elif email_or_fax == "fax":
                address_model = PhoneNumber
                confirm_rel = "faxes"
                error_fields = [
                    "fax",
                    "datetime",
                    "recipient",
                    "error_type",
                    "error_code",
                    "error_id",
                ]

            else:
                raise ValueError(
                    "get_review_data() called with invalid"
                    f" email_or_fax value: {email_or_fax}"
                )

            open_requests = (
                self.agency.foiarequest_set.get_open()
                .order_by("%s__status" % email_or_fax, email_or_fax)
                .exclude(**{email_or_fax: None})
                .select_related(
                    "agency__jurisdiction", "composer", "email", "fax", "portal"
                )
                .annotate(
                    latest_response=ExtractDay(
                        Cast(
                            Now()
                            - Max(
                                Case(
                                    When(
                                        communications__response=True,
                                        then="communications__datetime",
                                    )
                                )
                            ),
                            models.DurationField(),
                        )
                    )
                )
                .only(
                    "pk",
                    "status",
                    "title",
                    "slug",
                    "agency__jurisdiction__slug",
                    "agency__jurisdiction__id",
                    "composer__datetime_submitted",
                    "date_estimate",
                    "portal__name",
                    "email__email",
                    "email__name",
                    "email__status",
                    "fax__number",
                    "fax__status",
                )
            )
            grouped_requests = [
                (k, list(v))
                for k, v in groupby(open_requests, lambda f: getattr(f, email_or_fax))
            ]
            # do separate queries for per email addr/fax number stats
            # do annotations separately for performance reasons (limit joins)
            addresses = address_model.objects.annotate(
                error_count=Count("errors", distinct=True),
                last_error=Max("errors__datetime"),
            )
            addresses = addresses.in_bulk(g[0].pk for g in grouped_requests)
            addresses_confirm = address_model.objects.annotate(
                last_confirm=Max("%s__confirmed_datetime" % confirm_rel)
            )
            addresses_confirm = addresses_confirm.in_bulk(
                g[0].pk for g in grouped_requests
            )
            if email_or_fax == "email":
                addresses_open = address_model.objects.annotate(
                    last_open=Max("opens__datetime")
                )
                addresses_open = addresses_open.in_bulk(
                    g[0].pk for g in grouped_requests
                )

            review_data = []
            for addr, foias in grouped_requests:
                # fetch the address with the annotated stats
                addr = addresses[addr.pk]
                review_data.append(
                    {
                        "address": addr,
                        "primary": is_primary(email_or_fax, addr),
                        "error": addr.status == "error",
                        "errors": addr.errors.select_related(
                            "%s__communication__foia__agency__jurisdiction"
                            % email_or_fax
                        )
                        .order_by("-datetime")
                        .only(
                            *error_fields
                            + [
                                "%s__communication__foia__agency__jurisdiction__slug"
                                % email_or_fax,
                                "%s__communication__foia__slug" % email_or_fax,
                                "%s__communication__foia__title" % email_or_fax,
                            ]
                        )[:5],
                        "foias": foias,
                        "unacknowledged": any(f.status == "ack" for f in foias),
                        "total_errors": addr.error_count,
                        "last_error": addr.last_error,
                        "last_confirm": addresses_confirm[addr.pk].last_confirm,
                        "last_open": (
                            addresses_open[addr.pk].last_open
                            if email_or_fax == "email"
                            else None
                        ),
                        "checkbox_name": "foias-%d-%s-%d"
                        % (self.pk, email_or_fax, addr.pk),
                        "email_or_fax": email_or_fax,
                    }
                )
            return review_data

        review_data.extend(get_data("email"))
        review_data.extend(get_data("fax"))
        # snail mail
        foias = list(
            self.agency.foiarequest_set.get_open()
            .filter(email=None, fax=None)
            .select_related(
                "agency__jurisdiction", "composer", "email", "fax", "portal"
            )
            .annotate(
                latest_response=ExtractDay(
                    Cast(
                        Now()
                        - Max(
                            Case(
                                When(
                                    communications__response=True,
                                    then="communications__datetime",
                                )
                            )
                        ),
                        models.DurationField(),
                    )
                )
            )
            .only(
                "pk",
                "status",
                "title",
                "slug",
                "agency__jurisdiction__slug",
                "agency__jurisdiction__id",
                "composer__datetime_submitted",
                "date_estimate",
                "portal__name",
                "email__email",
                "email__name",
                "email__status",
                "fax__number",
                "fax__status",
            )
        )
        if foias:
            review_data.append(
                {
                    "address": "Snail Mail",
                    "foias": foias,
                    "checkbox_name": "%d-snail" % self.pk,
                    "unacknowledged": any(f.status == "ack" for f in foias),
                }
            )

        return review_data

    def update_contact(self, email_or_fax, foia_list, update_info, snail):
        """Updates the contact info on the agency and the provided requests."""
        is_email = isinstance(email_or_fax, EmailAddress) and not snail
        is_fax = isinstance(email_or_fax, PhoneNumber) and not snail

        if update_info:
            if is_fax:
                # The legacy form's fax replaces the primary email too
                _demote_primary_emails(self.agency)
            set_primary_contact(
                self.agency,
                email=email_or_fax if is_email else None,
                fax=email_or_fax if is_fax else None,
                snail=snail,
            )

        if is_email:
            # A broken fax is replaced by the agency's, so the request keeps a
            # fallback if the new email fails too
            agency_fax = self.agency.get_faxes().first()
            for foia in foia_list:
                foia.email = email_or_fax
                if foia.fax is None or foia.fax.status != "good":
                    foia.fax = agency_fax
                foia.save()

        elif is_fax:
            for foia in foia_list:
                foia.email = None
                foia.fax = email_or_fax
                foia.save()

        elif snail:
            for foia in foia_list:
                foia.email = None
                foia.fax = None
                foia.address = self.agency.get_addresses().first()
                foia.save()

    @property
    def repair_outcome(self):
        """What was done to this task, or None if nobody has acted on it

        Recorded in form_data, which is a JSONField already meant for what the
        resolving form submitted.  Deliberately not the note field: staff edit
        that as free text and a structured payload would clobber their notes.
        """
        if not self.form_data:
            return None
        return self.form_data.get("repair")

    @cached_property
    def repair_history(self):
        """The recorded repairs this task should show, oldest first

        A channel task shows the repairs that touched it.  An agency level
        task covers every channel, so it shows every repair on the agency
        while it was open -- including those made from its sibling channel
        tasks, which is where an agency's address changes over time show up.
        """
        if self.email_id is not None:
            return [repair.shown_on(self) for repair in self.repairs.all()]
        return [
            repair.shown_on(self)
            for repair in self.agency.review_repairs.all()
            if repair.datetime >= self.date_created
            and (
                not self.resolved
                or not self.date_done
                or repair.datetime <= self.date_done
            )
        ]

    @cached_property
    def successor(self):
        """The open task that reopened this channel after it was resolved

        A property rather than a FK: the link is derivable, and a FK would
        need backfilling for every existing task and could go stale.  Only
        matched on a channel -- an agency level task has none, and matching on
        the agency alone would link unrelated work.
        """
        if not self.resolved or self.email_id is None:
            return None
        return (
            ReviewAgencyTask.objects.filter(
                agency_id=self.agency_id, email_id=self.email_id, resolved=False
            )
            .order_by("-date_created", "-pk")
            .first()
        )

    @classmethod
    def repair_channels(
        cls,
        agency,
        user,
        *,
        new_email=None,
        channels=(),
        foias=(),
        snail=False,
        resolve=False,
        reply="",
        portal=None,
        refile_in_portal=False,
    ):
        """Repair one or several of an agency's channels in one pass

        The whole submission is one transaction: a repair that updated the
        agency's contact info but failed to resolve half the tasks would leave
        a staffer unable to tell what actually happened.

        Returns the tasks the repair covered, the requests a portal move
        skipped because they had nothing to resend, and the recorded repair.
        A submission that changes nothing and resolves nothing is not
        recorded, returns None for the repair, and leaves the tasks as they
        were.

        With a portal, the requests move to it instead of to an address, and
        no follow-up is sent: it would go through the portal too, doubling
        every request's portal work.  Requests likely filed in that portal already
        are pointed at it without being filed again, unless refile_in_portal.
        An email or snail mail repair leaves the agency's contact info alone;
        that is change_contact().
        """
        # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
        # pylint: disable=too-many-statements,import-outside-toplevel
        # MuckRock
        from muckrock.task.channels import filed_in_portal
        from muckrock.task.tasks import submit_review_update

        channel_pks = [channel.pk for channel in channels]
        foias = list(foias)
        foia_pks = [foia.pk for foia in foias]

        if not channel_pks:
            # No explicit channel selection: act on the tasks for the channels
            # the submitted requests are actually sitting on.
            channel_pks = {foia.email_id for foia in foias}
        # An agency level task has no channel because it covers them all, so
        # any repair on the agency is a repair on it too
        tasks = list(
            cls.objects.filter(agency=agency, resolved=False)
            .filter(Q(email__in=channel_pks) | Q(email=None))
            .select_related("email")
        )
        # Read before update_contact() repoints them.  Each task records the
        # requests moved off its own channel; the agency level task records
        # those on channels with no task of their own in this repair.
        moved_by_channel = Counter(foia.email_id for foia in foias)
        task_channels = {task_.email_id for task_ in tasks if task_.email_id}

        # A follow up without a contact change goes back to the same broken
        # address and bounces, reopening the task being resolved.  After a
        # portal move it would go through the portal too, doubling every
        # request's portal work.
        changed = new_email is not None or bool(snail) or portal is not None
        send_reply = bool(reply) and bool(foia_pks) and changed and portal is None

        resends, rerouted, skipped = [], [], []
        if portal is not None:
            already_filed = (
                set() if refile_in_portal else filed_in_portal(foias, portal)
            )
            resends, rerouted, skipped = cls._portal_resends(foias, already_filed)
            # A skipped request stays on its channel, so it was not moved
            moved_by_channel.subtract(foia.email_id for foia in skipped)
        requests_updated = len(foias) - len(skipped) if changed else 0
        portal_changed = portal is not None and (
            portal.pk is None or agency.portal_id != portal.pk
        )

        with transaction.atomic():
            # Read before update_contact() mends the agency
            before = ReviewAgencyRepair.snapshot(
                agency,
                set(channel_pks),
                moved_by_channel if changed else {},
                skipped,
                rerouted,
            )
            if portal is not None and portal.pk is None:
                portal.save()
            if portal is not None:
                cls._move_to_portal(agency, portal, resends, rerouted)
            elif changed:
                cls(agency=agency).update_contact(new_email, foias, False, snail)
            moved_uncovered = sum(
                count
                for email_id, count in moved_by_channel.items()
                if email_id not in task_channels
            )

            outcome_base = {
                "new_email": new_email.email if new_email is not None else None,
                "snail_mail": bool(snail),
                "portal": portal.name if portal is not None else None,
                "followup_sent": send_reply,
                "by": user.username if user is not None else None,
                "at": timezone.now().isoformat(),
            }
            # A skipped request is still blocked on its channel, so that task is
            # not done; the agency level task waits for every broken channel
            skipped_channels = {foia.email_id for foia in skipped}
            broken_left = (
                agency.foiarequest_set.get_open().filter(email__status="error").exists()
            )
            done = {
                task_.pk: (
                    task_.email_id not in skipped_channels
                    if task_.email_id
                    else not broken_left
                )
                for task_ in tasks
            }
            # A submission that changed nothing would read on the task as a
            # repair, hiding what still needs one
            if not (
                requests_updated or portal_changed or (resolve and any(done.values()))
            ):
                return tasks, skipped, rerouted, None

            repair = ReviewAgencyRepair.objects.create(
                agency=agency,
                user=user,
                new_email=new_email,
                portal=portal,
                snail_mail=bool(snail),
                requests_updated=requests_updated,
                followup_sent=send_reply,
                reply=reply if send_reply else "",
                before=before,
            )
            repair.tasks.set(tasks)
            repair.communications.set(comm for _foia, comm in resends)
            repair.skipped.set(skipped)
            repair.rerouted.set(rerouted)

            for task_ in tasks:
                outcome = dict(outcome_base)
                outcome["old_email"] = (
                    task_.email.email if task_.email is not None else None
                )
                if not changed:
                    outcome["requests_updated"] = 0
                elif task_.email_id:
                    outcome["requests_updated"] = moved_by_channel[task_.email_id]
                else:
                    outcome["requests_updated"] = moved_uncovered
                form_data = dict(task_.form_data or {})
                form_data["repair"] = outcome
                if resolve and done[task_.pk]:
                    task_.resolve(user, form_data)
                else:
                    task_.form_data = form_data
                    task_.save()

            if send_reply:
                transaction.on_commit(
                    lambda: submit_review_update.delay(
                        foia_pks, reply, repair_pk=repair.pk
                    )
                )

        return tasks, skipped, rerouted, repair

    @classmethod
    def change_contact(cls, agency, user, *, new_email=None, new_fax=None, snail=False):
        """Replace the agency's primary email and/or fax, or switch to snail mail

        A kind left as None keeps its current primary.  Moves no requests,
        sends nothing and resolves nothing.  Recorded on the tasks for the
        primary emails it replaced and on the agency level task.  Returns the
        recorded repair, or None when the agency already had this contact.
        """
        old_emails, old_faxes = cls._primary_contact_ids(agency)
        if snail:
            new_email = new_fax = None
            if not old_emails and not old_faxes:
                return None
        else:
            # Resubmitting the current primary of one kind alongside a new one
            # of the other must not read as a change to both
            new_email = _unless_current(new_email, old_emails)
            new_fax = _unless_current(new_fax, old_faxes)
            if new_email is None and new_fax is None:
                return None

        replaced = old_emails if snail or new_email is not None else []
        return cls._record_contact_change(
            agency, user, replaced, new_email=new_email, new_fax=new_fax, snail=snail
        )

    @staticmethod
    def _primary_contact_ids(agency):
        """The pks of the agency's primary emails and primary faxes"""
        emails = agency.agencyemail_set.filter(
            request_type="primary", email_type="to"
        ).values_list("email_id", flat=True)
        faxes = agency.agencyphone_set.filter(
            request_type="primary", phone__type="fax"
        ).values_list("phone_id", flat=True)
        return list(emails), list(faxes)

    @classmethod
    def _record_contact_change(
        cls, agency, user, replaced, *, new_email, new_fax, snail
    ):
        """Apply a contact change and record it as a repair

        Recorded on the tasks for the replaced primary emails and on the
        agency level task.
        """
        with transaction.atomic():
            before = ReviewAgencyRepair.snapshot(agency, set(replaced), {})
            set_primary_contact(agency, new_email, new_fax, snail)
            repair = ReviewAgencyRepair.objects.create(
                agency=agency,
                user=user,
                new_email=new_email,
                new_fax=new_fax,
                snail_mail=bool(snail),
                agency_info_updated=True,
                before=before,
            )
            repair.tasks.set(
                cls.objects.filter(agency=agency, resolved=False).filter(
                    Q(email__in=replaced) | Q(email=None)
                )
            )
        return repair

    @staticmethod
    def _portal_resends(foias, already_filed=frozenset()):
        """Sort a portal move's requests into resends, reroutes and skips

        A resend pairs the request with the first communication we sent, not
        the first communication: an agency reply can come first on imported
        requests.  A request in already_filed (pks) is rerouted, needing
        nothing to resend.  Any other request with nothing sent is skipped, to
        be left where it is rather than failing the whole repair.  Decided up
        front so the repair records only what actually moved.
        """
        resends, rerouted, skipped = [], [], []
        for foia in foias:
            if foia.pk in already_filed:
                rerouted.append(foia)
                continue
            comm = foia.communications.filter(response=False).first()
            if comm is None:
                skipped.append(foia)
            else:
                resends.append((foia, comm))
        return resends, rerouted, skipped

    @staticmethod
    def _move_to_portal(agency, portal, resends, rerouted=()):
        """Resubmit each request's initial communication through the portal

        The same thing as resending each request by hand: an initial
        submission goes through the manual portal path for every portal type,
        so each request gets its own Portal Task for a staffer to file.  A
        rerouted request only switches to the portal, keeping its status, so
        its follow-ups go there.  The portal becomes the agency's, which
        routes its new requests there too.
        """
        if agency.portal_id != portal.pk:
            agency.portal = portal
            agency.save()
        for foia in rerouted:
            _point_at_portal(foia)
        for foia, comm in resends:
            _point_at_portal(foia)
            foia.submit(comm=comm)

    def latest_response(self):
        """Returns the latest response from the agency"""
        # pylint: disable=import-outside-toplevel
        # MuckRock
        from muckrock.foia.models import FOIACommunication

        latest_communication = (
            FOIACommunication.objects.filter(foia__agency=self.agency)
            .order_by("-datetime")
            .first()
        )
        if latest_communication:
            return latest_communication.datetime
        else:
            return None

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"Review Agency Task\nAgency: {self.agency}\n"
            f"{settings.MUCKROCK_URL}{self.agency.get_absolute_url()}"
        )


class ReviewAgencyRepair(models.Model):
    """One repair submission on an agency's channels, as an audit trail

    A task shows the agency as it is now, which is the wrong question once it
    is resolved: the broken address drops off the task as soon as its requests
    are moved, and nothing records what the follow ups said or where they
    went (#1869, #1870).  This keeps what the channels looked like before the
    repair, what it changed them to, and the communications it sent.

    One row per submission rather than per task, because one submission can
    resolve several channel tasks and the agency level task at once.
    """

    agency = models.ForeignKey(
        "agency.Agency", on_delete=models.PROTECT, related_name="review_repairs"
    )
    user = models.ForeignKey(
        User, blank=True, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    datetime = models.DateTimeField(default=timezone.now, db_index=True)
    tasks = models.ManyToManyField(ReviewAgencyTask, related_name="repairs")

    # Not a hidden relation: merge_email_addresses discovers what to repoint
    # from the reverse relations, and would skip a hidden one
    new_email = models.ForeignKey(
        "communication.EmailAddress",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="review_repairs",
    )
    # Only set by a contact change; a repair moves requests to an email
    new_fax = models.ForeignKey(
        "communication.PhoneNumber",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="review_repairs",
    )
    portal = models.ForeignKey(
        "portal.Portal",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="review_repairs",
    )
    snail_mail = models.BooleanField(default=False)
    agency_info_updated = models.BooleanField(default=False)
    requests_updated = models.PositiveIntegerField(default=0)
    followup_sent = models.BooleanField(default=False)
    # Only the text that actually went out; a reply typed on a repair that
    # sent nothing must not read as if it had been sent
    reply = models.TextField(blank=True)

    # A frozen copy of the repaired channels and the agency's primary contacts
    # as they were before the repair.  JSON because it is a snapshot: the
    # point is that it does not follow the live rows as they change.
    before = models.JSONField(default=dict, blank=True)
    # Filled in by the follow up job as it sends each one, or, for a portal
    # move, the communications resubmitted through the portal
    communications = models.ManyToManyField(
        "foia.FOIACommunication", blank=True, related_name="+"
    )
    # Left on their channel by a portal move, having nothing to resend
    skipped = models.ManyToManyField("foia.FOIARequest", blank=True, related_name="+")
    # Switched to the portal by a portal move without being filed again
    rerouted = models.ManyToManyField("foia.FOIARequest", blank=True, related_name="+")

    class Meta:
        ordering = ["datetime", "pk"]

    def __str__(self):
        return "Repair of %s at %s" % (self.agency, self.datetime)

    @cached_property
    def channels(self):
        """The repaired channels as they were before the repair

        With their dates parsed back out of the JSON for display.
        """
        channels = []
        for channel in self.before.get("channels", []):
            channel = dict(channel)
            for key in ("last_error", "last_confirm"):
                if channel.get(key):
                    channel[key] = parse_datetime(channel[key])
            channels.append(channel)
        return channels

    def shown_on(self, task):
        """A copy of this repair narrowed to what one task covers

        A channel task gets only its own channel and the requests skipped on
        it; an agency level task gets every channel.
        """
        shown = copy.copy(self)
        shown.shown_channels = [
            channel
            for channel in self.channels
            if task.email_id is None or channel["email"] == task.email.email
        ]
        shown.other_channels = len(self.channels) - len(shown.shown_channels)
        shown.shown_skipped = shown.shown_requests(self.skipped, "requests_skipped")
        shown.shown_rerouted = shown.shown_requests(self.rerouted, "requests_rerouted")
        return shown

    def shown_requests(self, requests, key):
        """The requests a shown_on() copy lists under a snapshot key"""
        pks = {pk for channel in self.shown_channels for pk in channel.get(key, [])}
        return [foia for foia in requests.all() if foia.pk in pks]

    @property
    def contact_only(self):
        """Changed the agency's contact info without moving any requests"""
        return (
            self.agency_info_updated
            and not self.requests_updated
            and self.portal_display is None
        )

    @property
    def backfilled(self):
        """Recorded after the fact, with no snapshot or follow up links"""
        return bool(self.before.get("backfilled"))

    @property
    def new_email_display(self):
        """Where the requests went, including a backfilled address since gone"""
        if self.new_email is not None:
            return self.new_email.email
        return self.before.get("new_email")

    @property
    def portal_display(self):
        """The portal the requests moved to, including a backfilled one"""
        if self.portal is not None:
            return self.portal.name
        return self.before.get("portal")

    @staticmethod
    def snapshot(agency, channel_pks, moved_by_channel, skipped=(), rerouted=()):
        """What the repaired channels and the primary contacts look like now

        Called before update_contact() so it reads the broken state.
        """
        # pylint: disable=import-outside-toplevel
        # MuckRock
        from muckrock.task.channels import agency_channels

        skipped_by_channel = _pks_by_channel(skipped)
        rerouted_by_channel = _pks_by_channel(rerouted)
        channels = [
            {
                "email": channel.address.email,
                "status": channel.address.status,
                "classification": channel.classification,
                "is_primary": channel.is_primary,
                "last_error": _isoformat(channel.last_error),
                "last_error_code": channel.last_error_code,
                "last_error_reason": channel.last_error_reason,
                "last_error_message": channel.last_error_message,
                "error_count": channel.error_count,
                "last_confirm": _isoformat(channel.last_confirm),
                "requests_moved": moved_by_channel.get(channel.address.pk, 0),
                "requests_skipped": skipped_by_channel.get(channel.address.pk, []),
                "requests_rerouted": rerouted_by_channel.get(channel.address.pk, []),
            }
            for channel in agency_channels(agency)
            if channel.address.pk in channel_pks
        ]
        return {
            "channels": channels,
            "primary_emails": sorted(
                link.email.email
                for link in agency.agencyemail_set.select_related("email")
                if link.request_type == "primary" and link.email_type == "to"
            ),
            "primary_faxes": sorted(
                link.phone.number.as_national
                for link in agency.agencyphone_set.select_related("phone")
                if link.request_type == "primary" and link.phone.type == "fax"
            ),
        }


def _isoformat(value):
    """A datetime for JSON, or None"""
    return value.isoformat() if value is not None else None


def set_primary_contact(agency, email=None, fax=None, snail=False):
    """Make email and fax the agency's primaries, each replacing its kind

    Either may be None to leave that kind alone.  Snail mail demotes every
    primary email and fax.  Demoted links stay on the agency as "none".
    """
    # pylint: disable=import-outside-toplevel
    # MuckRock
    from muckrock.agency.models import AgencyEmail, AgencyPhone

    if email is not None or snail:
        _demote_primary_emails(agency)
    if fax is not None or snail:
        agency.agencyphone_set.filter(request_type="primary", phone__type="fax").update(
            request_type="none"
        )

    # Promote a link the agency already has rather than adding a second
    # one for the same address
    if email is not None:
        link = agency.agencyemail_set.filter(email=email).first()
        if link is None:
            link = AgencyEmail(email=email, agency=agency)
        link.request_type = "primary"
        link.email_type = "to"
        link.save()
    if fax is not None:
        link = agency.agencyphone_set.filter(phone=fax).first()
        if link is None:
            link = AgencyPhone(phone=fax, agency=agency)
        link.request_type = "primary"
        link.save()


def _demote_primary_emails(agency):
    """Leave the agency with no primary email, keeping the links"""
    agency.agencyemail_set.filter(request_type="primary", email_type="to").update(
        request_type="none", email_type="none"
    )


def _unless_current(new, current_ids):
    """A new primary contact, or None when it is already the only primary"""
    if new is not None and current_ids == [new.pk]:
        return None
    return new


def _pks_by_channel(foias):
    """Request pks keyed by the email address each is routed to"""
    by_channel = {}
    for foia in foias:
        by_channel.setdefault(foia.email_id, []).append(foia.pk)
    return by_channel


def _point_at_portal(foia):
    """Route a request to its agency's portal"""
    # update_address() keeps the email for a portal, and the review queue
    # would count the request as blocked on it again
    foia.email = None
    foia.update_address("portal", email=None, fax=None)


class FlaggedTask(Task):
    """A user has flagged a request, agency or jurisdiction"""

    type = "FlaggedTask"
    text = models.TextField()
    user = models.ForeignKey(User, blank=True, null=True, on_delete=models.PROTECT)
    # Allow FOIA to be set null, in the case that they add custom contact information,
    # which creates a flag task, and they try to edit the request before it is sent,
    # which will delete the request and return you to the composer
    foia = models.ForeignKey(
        "foia.FOIARequest", blank=True, null=True, on_delete=models.CASCADE
    )
    agency = models.ForeignKey(
        "agency.Agency", blank=True, null=True, on_delete=models.PROTECT
    )
    jurisdiction = models.ForeignKey(
        Jurisdiction, blank=True, null=True, on_delete=models.PROTECT
    )
    category = models.TextField(choices=FLAG_CATEGORIES, blank=True)

    objects = FlaggedTaskQuerySet.as_manager()

    def __str__(self):
        return "Flagged Task"

    def display(self):
        """Display something useful and identifing"""
        if self.foia:
            return self.foia.title
        elif self.agency:
            return self.agency.name
        elif self.jurisdiction:
            return self.jurisdiction.name
        else:
            return "None"

    def get_absolute_url(self):
        return reverse("flagged-task", kwargs={"pk": self.pk})

    def flagged_object(self):
        """Return the object that was flagged (should only ever be one, and never
        none)"""
        if self.foia:
            return self.foia
        elif self.agency:
            return self.agency
        elif self.jurisdiction:
            return self.jurisdiction
        else:
            raise AttributeError("No flagged object.")

    def reply(self, text):
        """Send an email reply to the user that raised the flag."""
        support.delay(self.user.pk, text, self.pk)

    def create_zoho_ticket(self):
        """Create a Zoho ticket"""

        def make_url(obj):
            """Make a URL"""
            if obj is None:
                return ""
            else:
                return '<p><a href="{}{}" target="_blank">{}</a></p>'.format(
                    settings.MUCKROCK_URL, obj.get_absolute_url(), obj
                )

        contact_id = self.get_contact_id(self.user)
        if contact_id is None:
            return None
        description = clean_html(self.text)
        subject = description[:50] or "-No Subject-"
        description = linebreaks(urlize(description))

        description += make_url(self.foia)
        description += make_url(self.agency)
        description += make_url(self.jurisdiction)

        email = (
            self.user.email
            if self.user and self.user.email
            else settings.DEFAULT_FROM_EMAIL
        )

        response = zoho_post(
            "tickets",
            json={
                "subject": subject,
                "departmentId": settings.ZOHO_DEPT_IDS["muckrock"],
                "contactId": contact_id,
                "email": email,
                "description": description,
                "channel": "Web",
                "category": "Flag",
                "subCategory": self.get_category_display(),
            },
        )
        response.raise_for_status()
        if response.status_code == 200:
            return response.json()["id"]
        else:
            return None

    def get_contact_id(self, user):
        """Get a zoho contact id for the contact with the given email address"""
        if user is None or not user.email:
            user = User.objects.get(username="MuckrockStaff")
        response = zoho_get("contacts/search", params={"limit": 1, "email": user.email})
        response.raise_for_status()
        if response.status_code == 200:
            contacts = response.json()
            if contacts["count"] > 0:
                return contacts["data"][0]["id"]

        # if we could not find an existing contact, we will create one
        response = zoho_post(
            "contacts",
            json={
                "lastName": user.profile.full_name
                or "Anonymous",  # lastName is required
                "email": user.email,
                "customFields": {"username": user.username},
            },
        )
        response.raise_for_status()
        if response.status_code == 200:
            return response.json()["id"]
        else:
            return None

    def create_zendesk_flag_ticket(self):
        description = self.text
        tag = self.category.replace(" ", "_")
        # automatically extend no response tags with the acknowledgment
        # status of the foia request
        if tag == "no_response" and self.foia:
            tag += "_ack" if self.foia.has_ack() else "_no_ack"
        tags = ["flag", tag]

        for obj_name in ["foia", "agency", "jurisdiction"]:
            obj = getattr(self, obj_name)
            if obj:
                description += f"\n{settings.MUCKROCK_URL}{obj.get_absolute_url()}"
                tags.append(f"{obj_name}_flag")

        if self.foia:
            description += (
                "\nNOTE: If the FOIA does not exist, "
                "the user may have deleted it, and you may safely close this ticket."
            )

        if self.user:
            entitlements = list(
                self.user.organizations.values_list(
                    "entitlement__slug", flat=True
                ).distinct()
            )
            if "free" in entitlements and len(entitlements) > 1:
                entitlements.remove("free")
            tags.extend(entitlements)
            requester_data = {
                "name": self.user.profile.full_name or self.user.username,
                "external_id": str(self.user.profile.uuid),
            }
            if self.user.email:
                requester_data["email"] = self.user.email
            org_data = {
                "name": self.user.profile.organization.name,
                "external_id": str(self.user.profile.organization.uuid),
            }
        else:
            requester_data = {"name": "Anonymous User"}
            org_data = None

        custom_fields = (
            [{"id": MR_NUMBER_FIELD, "value": self.foia.pk}] if self.foia else None
        )

        ticket_id = create_zendesk_ticket(
            subject=self.get_category_display() or "Generic Flag",
            description=description,
            tags=tags,
            requester_data=requester_data,
            org_data=org_data,
            custom_fields=custom_fields,
        )

        if self.foia and self.user and self.foia.has_perm(self.user, "change"):
            self.foia.notes.create(
                author=self.user,
                datetime=timezone.now(),
                note=f"Submitted help request:\n\n{self.text}\n\n"
                f"https://muckrock.zendesk.com/agent/tickets/{ticket_id}",
            )

        return ticket_id

    def check_permission(self, user):
        """Check if a user has permission to manage this task"""
        if self.foia:
            return self.foia.has_perm(user, "tasks")
        else:
            return super().check_permission(user)


class NewAgencyTask(Task):
    """A new agency has been created and needs approval"""

    type = "NewAgencyTask"
    user = models.ForeignKey(User, blank=True, null=True, on_delete=models.PROTECT)
    agency = models.ForeignKey("agency.Agency", on_delete=models.CASCADE)

    objects = NewAgencyTaskQuerySet.as_manager()

    def __str__(self):
        return "New Agency Task"

    def display(self):
        """Display something useful and identifying"""
        return self.agency.name

    def get_absolute_url(self):
        return reverse("new-agency-task", kwargs={"pk": self.pk})

    def approve(self):
        """Approves agency, resends pending requests to it"""
        self._resolve_agency()

    def reject(self, replacement_agency=None, msg_text=None):
        """Reject agency, resend to replacement if one is specified"""
        if replacement_agency is not None:
            self._resolve_agency(replacement_agency)
            if msg_text:
                self._send_rejection_email(
                    subject=f"Agency Updated: {self.agency}",
                    extra_context={"agency": self.agency, "text": msg_text},
                )
        else:
            self.agency.status = "rejected"
            self.agency.save()
            foias = list(
                self.agency.foiarequest_set.select_related("composer").annotate(
                    count=Count("composer__foias")
                )
            )
            self._notify_rejection(foias, msg_text)
            self._return_and_cleanup(foias)

    def _send_rejection_email(self, subject, extra_context):
        """Send the agency-rejection email. Callers own the subject and context.
        This adds the shared url and dispatches through the standard templates."""
        if not (self.user and self.user.email):
            logger.warning(
                "Skipping agency rejection email for task %s: no recipient email",
                self.pk,
            )
            return
        TemplateEmail(
            subject=subject,
            user=self.user,
            text_template="task/email/agency_rejected.txt",
            html_template="task/email/agency_rejected.html",
            extra_context={"url": settings.MUCKROCK_URL, **extra_context},
        ).send(fail_silently=False)

    def _notify_rejection(self, foias, msg_text):
        """Email the user that their agency was rejected with no viable replacement.
        Always sends an email, using default copy when staff provided no custom text."""
        if foias:
            if msg_text:
                subject = 'We need your help with your request, "{}"'.format(
                    foias[0].title
                )
            else:
                subject = 'Update on your request, "{}"'.format(foias[0].title)
            if len(foias) > 1:
                count = len(foias) - 1
                subject += ", and {} other{}".format(count, "" if count == 1 else "s")
        else:
            subject = f"Agency Rejected: {self.agency}"
        self._send_rejection_email(
            subject=subject,
            extra_context={
                "agency": self.agency,
                "foias": foias,
                "text": msg_text,
            },
        )

    def _return_and_cleanup(self, foias):
        """Return one credit per deleted request and reset emptied composers."""
        for foia in foias:
            foia.composer.return_requests(1)
            foia.delete()
        for composer in self.agency.composers.all():
            composer.agencies.remove(self.agency)
            if composer.foias.count() == 0:
                if composer.revokable():
                    composer.revoke()
                composer.status = "started"
                composer.save()

    def _resolve_agency(self, replacement_agency=None):
        """Approves or rejects an agency and re-submits the pending requests"""
        if replacement_agency:
            self.agency.status = "rejected"
            proxy_info = replacement_agency.get_proxy_info()
        else:
            self.agency.status = "approved"
            proxy_info = self.agency.get_proxy_info()
        self.agency.save()
        for foia in self.agency.foiarequest_set.all():
            # first switch foia to use replacement agency
            if replacement_agency:
                foia.agency = replacement_agency
                foia.save(comment="new agency task")
            if foia.communications.exists():
                # regenerate communication text in case jurisdiction changed
                comm = foia.communications.first()
                comm.communication = FOIATemplate.objects.render(
                    [foia.agency],
                    foia.user,
                    foia.composer.requested_docs,
                    edited_boilerplate=foia.composer.edited_boilerplate,
                    proxy=proxy_info.get("from_user"),
                )
                comm.save()
                foia.submit(clear=True)

    def spam(self, user):
        """Reject the agency and block the user"""
        self.agency.status = "rejected"
        self.agency.save()
        if self.user.is_authenticated:
            self.user.is_active = False
            self.user.save()
        self.agency.foiarequest_set.all().delete()

        send_mail(
            subject="%s blocked as spammer" % self.user.username,
            message=render_to_string(
                "text/task/spam.txt",
                {
                    "url": settings.MUCKROCK_URL + self.get_absolute_url(),
                    "spammer": self.user.username,
                    "moderator": user.username,
                    "agency": self.agency.name,
                },
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[settings.DEFAULT_FROM_EMAIL],
        )

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"New Agency Task\nAgency: {self.agency}\n"
            f"{settings.MUCKROCK_URL}{self.agency.get_absolute_url()}"
        )


class ResponseTask(Task):
    """A response has been received and needs its status set"""

    type = "ResponseTask"
    communication = models.ForeignKey(
        "foia.FOIACommunication", on_delete=models.PROTECT
    )
    created_from_orphan = models.BooleanField(default=False)
    # for predicting statuses
    predicted_status = models.CharField(
        max_length=13, choices=STATUS, blank=True, null=True
    )
    status_probability = models.IntegerField(blank=True, null=True)
    scan = models.BooleanField(default=False)

    objects = ResponseTaskQuerySet.as_manager()

    def __str__(self):
        return "Response Task"

    def get_absolute_url(self):
        return reverse("response-task", kwargs={"pk": self.pk})

    def set_status(self, status):
        """Forward to form logic, for use in classify_status task"""
        # pylint: disable=import-outside-toplevel
        # MuckRock
        from muckrock.task.forms import ResponseTaskForm

        form = ResponseTaskForm(task=self)
        form.set_status(status, set_foia=True, comms=[self.communication])

    def set_tracking_id(self, tracking_id):
        """Forward to form logic, for use in classify_status task"""
        # pylint: disable=import-outside-toplevel
        # MuckRock
        from muckrock.task.forms import ResponseTaskForm

        form = ResponseTaskForm(task=self)
        form.set_tracking_id(tracking_id, [self.communication])

    def set_price(self, price):
        """Forward to form logic, for use in classify_status task"""
        # pylint: disable=import-outside-toplevel
        # MuckRock
        from muckrock.task.forms import ResponseTaskForm

        form = ResponseTaskForm(task=self)
        form.set_price(price, [self.communication])

    def set_date_estimate(self, date_estimate):
        """Forward to form logic, for use in classify_status task"""
        # pylint: disable=import-outside-toplevel
        # MuckRock
        from muckrock.task.forms import ResponseTaskForm

        form = ResponseTaskForm(task=self)
        form.set_date_estimate(date_estimate, [self.communication])

    def check_permission(self, user):
        """Check if a user has permission to manage this task"""
        return self.communication.foia.has_perm(user, "tasks")

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"Response Task\nFOIA: {self.communication.foia}\n"
            f"{settings.MUCKROCK_URL}{self.communication.foia.get_absolute_url()}"
        )


class CrowdfundTask(Task):
    """Created when a crowdfund is finished"""

    type = "CrowdfundTask"
    crowdfund = models.ForeignKey("crowdfund.Crowdfund", on_delete=models.PROTECT)

    objects = CrowdfundTaskQuerySet.as_manager()

    def __str__(self):
        return "Crowdfund Task"

    def get_absolute_url(self):
        return reverse("crowdfund-task", kwargs={"pk": self.pk})

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"Crowdfund Task\nCrowdfund: {self.crowdfund}\n"
            f"{settings.MUCKROCK_URL}{self.crowdfund.get_absolute_url()}"
        )


class MultiRequestTask(Task):
    """Created when a composer with multiple agencies is created and needs
    approval.
    """

    type = "MultiRequestTask"
    composer = models.ForeignKey("foia.FOIAComposer", on_delete=models.PROTECT)

    objects = MultiRequestTaskQuerySet.as_manager()

    def __str__(self):
        return "Multi-Request Task"

    def get_absolute_url(self):
        return reverse("multirequest-task", kwargs={"pk": self.pk})

    def submit(self, agency_list):
        """Submit the composer"""
        # pylint: disable=import-outside-toplevel
        # MuckRock
        from muckrock.foia.tasks import composer_delayed_submit

        logger.info("Multirequest Task submit: %s, %s", self.pk, agency_list)

        return_requests = 0
        with transaction.atomic():
            for agency in self.composer.agencies.all():
                if str(agency.pk) not in agency_list:
                    self.composer.agencies.remove(agency)
                    self.composer.foias.filter(agency=agency).delete()
                    return_requests += 1
            self.composer.return_requests(return_requests)
            transaction.on_commit(
                lambda: composer_delayed_submit.apply_async(
                    args=(self.composer.pk, True, None)
                )
            )

    def reject(self):
        """Reject the composer and return the user their requests"""
        logger.info("Multirequest Task reject: %s", self.pk)
        with transaction.atomic():
            self.composer.foias.all().delete()
            self.composer.return_requests()
            self.composer.status = "started"
            self.composer.save()

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"MultiRequest Task\nComposer: {self.composer}\n"
            f"{settings.MUCKROCK_URL}{self.composer.get_absolute_url()}"
        )

    def check_foias_processing(self):
        """Check if all of the requests are processing"""
        return all(f.status == "submitted" for f in self.composer.foias.all())


class PortalTask(Task):
    """An admin needs to interact with a portal"""

    type = "PortalTask"
    communication = models.ForeignKey(
        "foia.FOIACommunication", on_delete=models.PROTECT
    )
    category = models.CharField(max_length=1, choices=PORTAL_CATEGORIES)
    reason = models.TextField(blank=True)

    objects = PortalTaskQuerySet.as_manager()

    def __str__(self):
        return "Portal Task"

    def display(self):
        """Display something useful and identifing"""
        return self.communication.foia.title

    def get_absolute_url(self):
        return reverse("portal-task", kwargs={"pk": self.pk})

    def set_status(self, status):
        """Set the status of the comm and FOIA affiliated with this task"""
        comm = self.communication
        comm.status = status
        comm.save()
        comm.foia.status = status
        comm.foia.save(comment="portal task")
        comm.foia.update()

    def check_permission(self, user):
        """Check if a user has permission to manage this task"""
        return self.communication.foia.has_perm(user, "tasks")

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"Portal Task\nFOIA: {self.communication.foia}\n"
            f"{settings.MUCKROCK_URL}{self.communication.foia.get_absolute_url()}"
        )


class NewPortalTask(Task):
    """A portal has been detected where we do not have one in the system"""

    type = "NewPortalTask"
    communication = models.ForeignKey(
        "foia.FOIACommunication", on_delete=models.PROTECT
    )
    portal_type = models.CharField(choices=PORTAL_TYPES, max_length=11)

    objects = NewPortalTaskQuerySet.as_manager()

    def __str__(self):
        return "New Portal Task"

    def display(self):
        """Display something useful and identifing"""
        return self.communication.foia.title

    def get_absolute_url(self):
        return reverse("new-portal-task", kwargs={"pk": self.pk})

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"New Portal Task\nFOIA: {self.communication.foia}\n"
            f"{settings.MUCKROCK_URL}{self.communication.foia.get_absolute_url()}"
        )


# Retired Tasks


# Un-retire for now to keep tabs on how Gloo is doing
class StatusChangeTask(Task):
    """A user has changed the status on a request"""

    type = "StatusChangeTask"
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    old_status = models.CharField(max_length=255)
    foia = models.ForeignKey("foia.FOIARequest", on_delete=models.PROTECT)

    objects = StatusChangeTaskQuerySet.as_manager()

    def __str__(self):
        return "Status Change Task"

    def get_absolute_url(self):
        return reverse("status-change-task", kwargs={"pk": self.pk})

    def check_permission(self, user):
        """Check if a user has permission to manage this task"""
        return self.foia.has_perm(user, "tasks")

    def get_ticket_info(self):
        """For task specific ticket info"""
        return (
            f"Status Change Task\nFOIA: {self.foia}\n"
            f"{settings.MUCKROCK_URL}{self.foia.get_absolute_url()}"
        )


class ProjectReviewTask(Task):
    """Created when a project is published and needs approval."""

    type = "ProjectReviewTask"
    project = models.ForeignKey("project.Project", on_delete=models.PROTECT)
    notes = models.TextField(blank=True)

    objects = ProjectReviewTaskQuerySet.as_manager()

    def __str__(self):
        return "Project Review Task"

    def get_absolute_url(self):
        return reverse("projectreview-task", kwargs={"pk": self.pk})

    def reply(self, text, action="reply"):
        """Send an email reply to the user that raised the flag."""
        send_to = [contributor.email for contributor in self.project.contributors.all()]
        project_email = TemplateEmail(
            to=send_to,
            extra_context={"action": action, "message": text, "task": self},
            subject="%s %s" % (self.project, action),
            text_template="message/project/%s.txt" % action,
            html_template="message/project/%s.html" % action,
        )
        project_email.send(fail_silently=False)
        return project_email

    def approve(self, text):
        """Mark the project approved and notify the user."""
        self.project.approved = True
        self.project.date_approved = date.today()
        self.project.save()
        return self.reply(text, "approved")

    def reject(self, text):
        """Mark the project private and notify the user."""
        self.project.private = True
        self.project.save()
        return self.reply(text, "rejected")


class GenericTask(Task):
    """A generic task"""

    subject = models.CharField(max_length=255)
    body = models.TextField(blank=True)
    objects = TaskQuerySet.as_manager()

    def __str__(self):
        return "Generic Task"


class FailedFaxTask(Task):
    """
    Deprecated: keeping this model around to not lose historical data
    A fax for this communication failed"""

    type = "FailedFaxTask"
    communication = models.ForeignKey(
        "foia.FOIACommunication", on_delete=models.PROTECT
    )
    reason = models.CharField(max_length=255, blank=True, default="")
    objects = TaskQuerySet.as_manager()

    def __str__(self):
        return "Failed Fax Task"

    def get_absolute_url(self):
        return reverse("failed-fax-task", kwargs={"pk": self.pk})


class RejectedEmailTask(Task):
    """
    Deprecated: Keeping this model around to not lose historical data

    A FOIA request has had an outgoing email rejected"""

    type = "RejectedEmailTask"
    categories = (("b", "Bounced"), ("d", "Dropped"))
    category = models.CharField(max_length=1, choices=categories)
    foia = models.ForeignKey(
        "foia.FOIARequest", blank=True, null=True, on_delete=models.PROTECT
    )
    email = models.EmailField(blank=True)
    error = models.TextField(blank=True)
    objects = TaskQuerySet.as_manager()

    def __str__(self):
        return "Rejected Email Task"

    def get_absolute_url(self):
        return reverse("rejected-email-task", kwargs={"pk": self.pk})


class StaleAgencyTask(Task):
    """Deprecated: Replaced by review agency task

    An agency has gone stale"""

    type = "StaleAgencyTask"
    agency = models.ForeignKey("agency.Agency", on_delete=models.PROTECT)

    objects = models.Manager()

    def __str__(self):
        return "Stale Agency Task"

    def get_absolute_url(self):
        return reverse("stale-agency-task", kwargs={"pk": self.pk})


class NewExemptionTask(Task):
    """
    Depracted: folded into flag tasks

    Created when a new exemption is submitted for our review."""

    type = "NewExemptionTask"
    foia = models.ForeignKey("foia.FOIARequest", on_delete=models.PROTECT)
    language = models.TextField()
    user = models.ForeignKey(User, on_delete=models.PROTECT)

    objects = models.Manager()

    def __str__(self):
        return "New Exemption Task"

    def display(self):
        """Display something useful and identifing"""
        return self.foia.title

    def get_absolute_url(self):
        return reverse("newexemption-task", kwargs={"pk": self.pk})


# Not a task, but used by tasks
class BlacklistDomain(models.Model):
    """A domain to be blacklisted from sending us emails"""

    domain = models.CharField(max_length=255)

    def __str__(self):
        return self.domain

    def resolve_matches(self):
        """Resolves any orphan tasks that match this blacklisted domain."""
        tasks_to_resolve = OrphanTask.objects.get_from_domain(self.domain)
        for task in tasks_to_resolve:
            task.resolve()


class FileDownloadLink(models.Model):
    """A URL to look for in communications which needs to be downloaded"""

    name = models.CharField(max_length=255, help_text="The name of the download site")
    url = models.CharField(
        max_length=255,
        help_text="The URL to look for in the communication text. "
        "You may use * to match anything: 'https://*.sharefile.com'",
    )

    def __str__(self):
        return self.name
