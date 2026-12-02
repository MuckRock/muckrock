"""
Models for the organization application
"""

# Django
from django.contrib.auth.models import User
from django.db import models, transaction
from django.db.models.expressions import F
from django.db.models.functions import Greatest
from django.urls import reverse

# Standard Library
import json
import logging
from uuid import uuid4

# Third Party
import stripe

# MuckRock
from muckrock.core.utils import squarelet_post
from muckrock.foia.exceptions import InsufficientRequestsError
from muckrock.organization.exceptions import PaymentActionRequired
from muckrock.organization.querysets import OrganizationQuerySet
from muckrock.organization.stats_api.models import OrganizationStats

logger = logging.getLogger(__name__)
stripe.api_version = "2015-10-16"

# pylint:disable=too-many-positional-arguments


def _calc_ent_requests(ent_data):
    """Compute the request quota for one entitlement entry.

    Uses ent_data["quantity"] (the per-subscription billing quantity sent by
    Squarelet) rather than the stale org-level max_users field.
    """
    r = ent_data["resources"]
    base = r.get("base_requests", 0)
    per_user = r.get("requests_per_user", 0)
    minimum = r.get("minimum_users", 1)
    quantity = ent_data.get("quantity", 1)
    return base + max(0, quantity - minimum) * per_user


class Organization(models.Model):
    """Orginization to allow pooled requests and collaboration"""

    objects = OrganizationQuerySet.as_manager()

    uuid = models.UUIDField(
        "UUID", unique=True, editable=False, default=uuid4, db_index=True
    )

    users = models.ManyToManyField(
        User, through="organization.Membership", related_name="organizations"
    )

    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    private = models.BooleanField(default=False)
    individual = models.BooleanField(default=True)
    entitlement = models.ForeignKey(
        "organization.Entitlement", on_delete=models.PROTECT, null=True
    )
    card = models.CharField(max_length=255, blank=True)
    avatar_url = models.URLField(max_length=255, blank=True)

    requests_per_month = models.IntegerField(
        default=0,
        help_text="How many monthly requests this organization gets each month",
    )
    monthly_requests = models.IntegerField(
        default=0,
        help_text="How many recurring monthly requests are left for this month - "
        "these do not roll over and are just reset to `requests_per_month` on "
        "`date_update`",
    )
    number_requests = models.PositiveIntegerField(
        default=0,
        help_text="How many individually purchased requests this organization has - "
        "these never expire and are unaffected by the monthly roll over",
    )
    date_update = models.DateField(null=True)

    payment_failed = models.BooleanField(default=False)
    verified_journalist = models.BooleanField(
        default=False,
        help_text="This organization is a verified journalistic organization",
    )

    merged = models.ForeignKey(
        to="self",
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The organization this organization was merged in to",
        blank=True,
        null=True,
    )

    members = models.ManyToManyField(
        to="self",
        related_name="groups",
        help_text=(
            "Organizations which are members of this organization "
            "(useful for trade associations or other member groups)"
        ),
        blank=True,
        symmetrical=False,
    )
    parent = models.ForeignKey(
        to="self",
        on_delete=models.PROTECT,
        related_name="children",
        help_text="The parent organization",
        blank=True,
        null=True,
    )
    share_resources = models.BooleanField(
        default=True,
        help_text=(
            "Share resources (subscriptions, credits) with all children and member "
            "organizations. Global toggle that applies to all relationships."
        ),
    )

    def __str__(self):
        if self.individual:
            return "{} (Individual)".format(self.name)
        else:
            return self.name

    @property
    def display_name(self):
        """Display 'Personal Account' for individual organizations"""
        if self.individual:
            return "Personal Account"
        else:
            return self.name

    @property
    def monthly_requests_used(self):
        """Monthly requests spent this period, kept within the allowance.

        `monthly_requests` is the balance left, not the allowance, and
        `return_requests` can push it above `requests_per_month` after a reset.
        """
        remaining = min(max(self.monthly_requests, 0), self.requests_per_month)
        return self.requests_per_month - remaining

    def get_absolute_url(self):
        """The url for this object"""
        return reverse("org-detail", kwargs={"slug": self.slug})

    def has_member(self, user):
        """Is the user a member of this organization?"""
        return self.users.filter(pk=user.pk).exists()

    def has_admin(self, user):
        """Is the user an admin of this organization?"""
        return self.users.filter(pk=user.pk, memberships__admin=True).exists()

    @transaction.atomic
    def update_data(self, data):
        """Set updated data from squarelet"""
        logger.info("update data org %s %s", self.pk, data)

        if data.get("merged") and not self.merged:
            self.merge(data["merged"])

        if data["entitlements"]:
            # Pick primary entitlement (highest feature_level) for FK / display
            primary = max(
                data["entitlements"],
                key=lambda e: e["resources"].get("feature_level", 0),
            )
            self.entitlement, _created = Entitlement.objects.update_or_create(
                slug=primary["slug"],
                defaults={
                    "name": primary["name"],
                    "description": primary["description"],
                    "resources": primary["resources"],
                },
            )
            date_update = primary["date_update"]
        else:
            self.entitlement, _created = Entitlement.objects.get_or_create(
                slug="free", defaults={"name": "Free"}
            )
            date_update = None

        # sum requests across all entitlements (returns 0 for empty list / free org)
        self.requests_per_month = sum(
            _calc_ent_requests(ent_data) for ent_data in data["entitlements"]
        )

        # if date update has changed, then this is a monthly restore of the
        # subscription, and we should restore monthly requests.  If not, requests
        # per month may have changed if they changed their plan or their user count,
        # in which case we should add the difference to their monthly requests
        # if requests per month increased
        if self.date_update == date_update:
            # add additional monthly requests immediately
            self.monthly_requests = F("monthly_requests") + Greatest(
                self.requests_per_month - F("requests_per_month"), 0
            )
        else:
            # reset monthly requests when date_update is updated
            self.monthly_requests = self.requests_per_month
            self.date_update = date_update

        # set relationships
        if data.get("parent"):
            self.parent, _ = Organization.objects.squarelet_update_or_create(
                data["parent"]["uuid"], data["parent"]
            )

        # update the remaining fields
        fields = [
            "name",
            "slug",
            "individual",
            "private",
            "card",
            "payment_failed",
            "avatar_url",
            "verified_journalist",
            "share_resources",
        ]
        for field in fields:
            if field in data:
                setattr(self, field, data[field])

        # leave out number_requests from the save
        # so a concurrent balance change isn't clobbered, see #2354
        update_fields = fields + [
            "entitlement",
            "requests_per_month",
            "monthly_requests",
            "date_update",
            "parent",
            "merged",
        ]
        self.save(update_fields=update_fields)

        if data.get("groups"):
            groups = []
            for group_data in data["groups"]:
                group, _ = Organization.objects.squarelet_update_or_create(
                    group_data["uuid"], group_data
                )
                groups.append(group)
            self.groups.set(groups)

    @transaction.atomic
    def merge(self, uuid):
        """Merge this org into another org"""
        other = Organization.objects.get(uuid=uuid)
        logger.info("Merge orgs: %d %d", self.pk, other.pk)
        self.composers.update(organization=other)

        # add all users not already in the other organization
        self.memberships.exclude(user__in=other.users.all()).update(organization=other)
        other.memberships.filter(
            user__in=self.memberships.filter(active=True).values("user")
        ).update(active=True)
        self.memberships.all().delete()

        self.children.update(parent=other)

        groups = self.groups.all()
        other.groups.add(*groups)
        self.groups.all().delete()

        members = self.members.all()
        other.members.add(*members)
        self.members.all().delete()

        # OrganizationStats is a per-org watermark, obsolete once merged away
        OrganizationStats.objects.filter(organization=self).delete()

        self.merged = other

    @transaction.atomic
    def make_requests(self, amount):
        """Try to deduct requests from the organization's balance

        Consumes requests in priority order:
        1. Own monthly requests
        2. Own regular (purchased) requests
        3. Parent monthly requests (if parent.share_resources=True)
        4. Parent regular requests (if parent.share_resources=True)
        5. Group monthly requests (for each group where group.share_resources=True)
        6. Group regular requests (for each group where group.share_resources=True)

        Args:
            amount: Number of requests to consume

        Returns:
            dict: {"monthly": count, "regular": count} - breakdown of consumed requests

        Raises:
            InsufficientRequestsError: If not enough requests available across
            all sources
        """
        request_count = {"monthly": 0, "regular": 0}

        # Lock this organization and related organizations for update to prevent
        # race conditions
        organization = Organization.objects.select_for_update().get(pk=self.pk)
        if organization.parent and organization.parent.share_resources:
            parent = Organization.objects.select_for_update().get(
                pk=organization.parent_id
            )
        else:
            parent = None
        groups = organization.groups.filter(share_resources=True).select_for_update()

        def deduct_requests(amount, organization, field):
            """Helper to deduct requests from a specific field on an organization"""
            # Calculate how much to deduct: take up to the amount requested,
            # but no more than what's available in this field
            deduct_amount = min(amount, getattr(organization, field))
            amount -= deduct_amount
            setattr(organization, field, getattr(organization, field) - deduct_amount)
            # Return remaining amount needed and how much we deducted
            return amount, deduct_amount

        # Build list of organizations to consume from in priority order
        organizations = [organization]
        if parent:
            organizations.append(parent)
        organizations.extend(groups)

        # Consume requests from each organization in priority order
        for current_organization in organizations:
            # For each organization, consume monthly requests first, then regular
            for field, count in [
                ("monthly_requests", "monthly"),
                ("number_requests", "regular"),
            ]:
                amount, deduct_amount = deduct_requests(
                    amount, current_organization, field
                )
                request_count[count] += deduct_amount
                if amount == 0:
                    break
            update_fields = ["monthly_requests", "number_requests"]
            current_organization.save(update_fields=update_fields)
            if amount == 0:
                break

        if amount > 0:
            # Raising an error here will cancel the current atomic transaction
            # No changes to the organizations will be committed to the database
            raise InsufficientRequestsError(amount)

        return request_count

    def return_requests(self, amounts):
        """Return requests to the organization's balance"""
        self.monthly_requests = F("monthly_requests") + amounts["monthly"]
        self.number_requests = F("number_requests") + amounts["regular"]
        update_fields = ["monthly_requests", "number_requests"]
        self.save(update_fields=update_fields)

    def add_requests(self, amount):
        """Add requests"""
        self.number_requests = F("number_requests") + amount
        self.save(update_fields=["number_requests"])

    def get_total_number_requests(self):
        """Pooled purchased (non-expiring) requests across this org and the orgs
        it shares resources with."""
        # .all() + Python-side filter (not .filter()) so a prefetched groups
        # cache satisfies this without a per-row query — same reason as the DC
        # get_total_ai_credits refactor.
        number_requests = self.number_requests
        if self.parent and self.parent.share_resources:
            number_requests += self.parent.number_requests
        for group in self.groups.all():
            if group.share_resources:
                number_requests += group.number_requests
        return number_requests

    def get_total_monthly_requests(self):
        """Pooled monthly requests remaining this month across this org and the
        orgs it shares resources with (the balance, not the allowance)."""
        monthly_requests = self.monthly_requests
        if self.parent and self.parent.share_resources:
            monthly_requests += self.parent.monthly_requests
        for group in self.groups.all():
            if group.share_resources:
                monthly_requests += group.monthly_requests
        return monthly_requests

    def get_total_requests_per_month(self):
        """Pooled monthly request allowance across this org and the orgs it
        shares resources with.
        """
        requests_per_month = self.requests_per_month
        if self.parent and self.parent.share_resources:
            requests_per_month += self.parent.requests_per_month
        for group in self.groups.all():
            if group.share_resources:
                requests_per_month += group.requests_per_month
        return requests_per_month

    def pay(self, amount, description, token, save_card, metadata, fee_amount=0):
        """Pay via Squarelet API.

        Raises PaymentActionRequired if 3DS authentication is needed.
        """
        resp = squarelet_post(
            "/api/charges/",
            data={
                "organization": self.uuid,
                "amount": amount,
                "fee_amount": fee_amount,
                "description": description,
                "token": token,
                "save_card": save_card,
                "metadata": json.dumps(metadata),
            },
        )
        logger.info("Squarelet response: %s %s", resp.status_code, resp.content)
        if resp.status_code == 402:
            data = resp.json()
            raise PaymentActionRequired(
                data["client_secret"],
                data["payment_intent_id"],
            )
        resp.raise_for_status()
        resp_json = resp.json()
        if "card" in resp_json:
            self.card = resp_json["card"]
            self.save(update_fields=["card"])

    def confirm_payment_intent(self, payment_intent_id):
        """Confirm a charge after 3DS authentication via Squarelet API."""
        resp = squarelet_post(
            "/api/charges/confirm/",
            data={
                "organization": self.uuid,
                "payment_intent_id": payment_intent_id,
            },
        )
        resp.raise_for_status()
        resp_json = resp.json()
        if "card" in resp_json:
            self.card = resp_json["card"]
            self.save(update_fields=["card"])


class Membership(models.Model):
    """Through table for organization membership"""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="memberships")
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="memberships"
    )
    active = models.BooleanField(default=False)
    admin = models.BooleanField(default=False)

    class Meta:
        unique_together = ("user", "organization")

    def __str__(self):
        return "{} in {}".format(self.user, self.organization)


# remove, convert to entitlement
class Plan(models.Model):
    """Plans that organizations can subscribe to"""

    name = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(max_length=255, unique=True)

    minimum_users = models.PositiveSmallIntegerField(default=1)
    base_requests = models.PositiveSmallIntegerField(default=0)
    requests_per_user = models.PositiveSmallIntegerField(default=0)
    feature_level = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return self.name


class Entitlement(models.Model):
    """Entitlements represent features and resources an organization has paid for"""

    name = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(max_length=255, unique=True)
    description = models.TextField()

    resources = models.JSONField(default=dict)
    resource_fields = {
        "minimum_users": 1,
        "feature_level": 0,
        "base_requests": 0,
        "requests_per_user": 0,
    }

    def __str__(self):
        return self.name


# dynamically create properties for all defined resource fields
for field_, default in Entitlement.resource_fields.items():
    setattr(
        Entitlement,
        field_,
        property(lambda self, f=field_, d=default: self.resources.get(f, d)),
    )
