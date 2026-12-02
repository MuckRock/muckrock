# -*- coding: utf-8 -*-
"""
Lowercase every email address and merge the rows that collide as a result

One real mailbox should be one EmailAddress row.  Before the local part was
normalized, the same mailbox accumulated case-sensitive rows. Every consumer of
an email address (a request's contact, the error history, the review agency task
queue) treats a row as a mailbox, so we merge these split rows.

Run with --dry-run first.  The plan it prints is the review artifact.
"""

# Django
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count, Max
from django.db.models.functions import Lower

# Standard Library
import sys
from collections import defaultdict, namedtuple

# MuckRock
from muckrock.communication.models import (
    EmailAddress,
    EmailCommunication,
    EmailError,
    EmailOpen,
)

# Most specific first -- used to pick the surviving AgencyEmail link when
# collapsing duplicate links of one request type.
EMAIL_TYPE_RANK = ["to", "cc", "none"]


# One mailbox's rows, the survivor already chosen, plus the reference weights
# that chose it -- carried together so the report and the merge agree.
Group = namedtuple("Group", ["canonical_pk", "pks", "weights", "breakdown"])

# How a disagreement over status is settled, with the evidence behind it
StatusDecision = namedtuple(
    "StatusDecision", ["status", "statuses", "last_bounce", "last_alive"]
)


def _rank(value, ranking):
    """Position in a precedence list, unknown values sorting last"""
    try:
        return ranking.index(value)
    except ValueError:
        return len(ranking)


def _latest(queryset, field):
    """The newest value of a datetime field, or None"""
    return queryset.aggregate(latest=Max(field))["latest"]


def _decide_status(addresses):
    """Settle spellings of one mailbox that disagree on status

    Returns None when every spelling agrees, since nothing needs deciding.

    Only a bounce counts as evidence that a mailbox failed: both code paths
    that mark an address as error -- the mailgun bounce webhook and a failed
    send -- record an EmailError at the same moment, so an error flag with no
    bounce behind it came from an admin edit or predates bounce records.  A
    reply from the address or an open of our mail counts as evidence that it
    works.  The newest evidence wins, and with no bounce at all the mailbox is
    treated as working.

    Getting this wrong is not symmetric.  A wrongly working address corrects
    itself: the next send bounces, the webhook marks it error and the request
    falls back to fax or mail.  A wrongly errored address stays that way --
    nothing ever sets an address back to good -- and quietly diverts every
    request routed to it.
    """
    statuses = sorted({address.status for address in addresses})
    if len(statuses) == 1:
        return None
    pks = [address.pk for address in addresses]
    last_bounce = _latest(EmailError.objects.filter(recipient__in=pks), "datetime")
    signs_of_life = [
        _latest(EmailCommunication.objects.filter(from_email__in=pks), "sent_datetime"),
        _latest(EmailOpen.objects.filter(recipient__in=pks), "datetime"),
    ]
    last_alive = max((when for when in signs_of_life if when), default=None)
    bounced_last = last_bounce is not None and (
        last_alive is None or last_bounce > last_alive
    )
    return StatusDecision(
        status="error" if bounced_last else "good",
        statuses=statuses,
        last_bounce=last_bounce,
        last_alive=last_alive,
    )


def _day(when):
    """A datetime as a date for the report"""
    return when.date().isoformat() if when else "none"


class Command(BaseCommand):
    """Lowercase and merge colliding email addresses"""

    help = (
        "Lowercase every EmailAddress and merge the rows that collide. "
        "Use --dry-run to print the plan without writing."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be merged without writing anything",
        )

    def handle(self, *args, **options):
        # pylint: disable=broad-except
        dry_run = options["dry_run"]

        groups = self._find_collisions()
        self.stdout.write(f"{len(groups)} mailbox(es) split across multiple rows")

        merged = 0
        failed = 0
        for group in groups:
            try:
                self._report_group(group)
                if not dry_run:
                    self._merge_group(group.canonical_pk, group.pks)
                merged += 1
            except Exception as exc:
                failed += 1
                self.stderr.write(
                    self.style.ERROR(
                        f"Failed to merge group {group.canonical_pk}: {exc}"
                    )
                )
                self.stderr.write(repr(sys.exc_info()[1]))

        # Rows with no collision still need their stored casing fixed.  This is
        # separate from the merge: nothing has to move, only the value changes.
        lowercased = self._lowercase_remaining(dry_run, groups)

        verb = "would merge" if dry_run else "merged"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} {merged} group(s), {failed} failed, "
                f"{lowercased} non-colliding row(s) lowercased"
            )
        )

    def _find_collisions(self):
        """Every group of rows for one mailbox, with the survivor chosen

        Which spelling the survivor happens to carry does not matter, because
        EmailAddress.save() lowercases it on the way out; this command needs
        no canonical-spelling logic of its own.
        """
        colliding = (
            EmailAddress.objects.annotate(lowered=Lower("email"))
            .values("lowered")
            .annotate(count=Count("pk"))
            .filter(count__gt=1)
            .values_list("lowered", flat=True)
        )
        groups = []
        for lowered in colliding:
            pks = list(
                EmailAddress.objects.annotate(lowered=Lower("email"))
                .filter(lowered=lowered)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            weights, breakdown = self._reference_counts(pks)
            groups.append(
                Group(
                    canonical_pk=self._pick_canonical(weights),
                    pks=pks,
                    weights=weights,
                    breakdown=breakdown,
                )
            )
        return groups

    @staticmethod
    def _pick_canonical(weights):
        """The row the most other rows already point at

        Reference count measures how established a row actually is, where pk
        age only proxies for it: the heaviest row is the one the rest of the
        system is really using.  Keeping it also means the fewest references
        have to move, which shrinks each transaction and the surface where a
        PROTECT failure can bite.

        Ties fall back to the lowest pk so the choice never depends on row
        ordering -- otherwise a dry-run report could stop predicting the real
        run.
        """
        return max(weights, key=lambda pk: (weights[pk], -pk))

    def _reference_counts(self, pks):
        """Rows pointing at each address, in total and per relation

        One query per relation, feeding both the canonical choice and the
        dry-run report rather than being counted twice.
        """
        weights = dict.fromkeys(pks, 0)
        breakdown = {}
        for rel in self._repointable_relations():
            field_name = rel.field.name
            rows = (
                rel.related_model.objects.filter(**{f"{field_name}__in": pks})
                .values(field_name)
                .annotate(count=Count("pk", distinct=True))
            )
            counts = {row[field_name]: row["count"] for row in rows}
            if counts:
                breakdown[f"{rel.related_model._meta.label}.{field_name}"] = counts
            for pk, count in counts.items():
                weights[pk] += count
        return weights, breakdown

    def _report_group(self, group):
        """Print what will happen to one group

        The report is the review artifact, so it names the weight behind the
        choice: a bare "keeping pk=N" cannot be reviewed.
        """
        addresses = EmailAddress.objects.in_bulk(group.pks)
        canonical = addresses[group.canonical_pk]
        losers = [addresses[pk] for pk in group.pks if pk != group.canonical_pk]
        self.stdout.write(
            f"  {canonical.email.lower()}: keeping pk={group.canonical_pk} "
            f"({canonical.email!r}, "
            f"{group.weights[group.canonical_pk]} reference(s)), removing "
            + ", ".join(
                f"pk={a.pk} ({a.email!r}, {group.weights[a.pk]} reference(s))"
                for a in losers
            )
        )
        decision = _decide_status([canonical] + losers)
        if decision:
            self.stdout.write(
                f"      status: {' + '.join(decision.statuses)} -> {decision.status} "
                f"(last bounce {_day(decision.last_bounce)}, "
                f"last reply or open {_day(decision.last_alive)})"
            )
        for relation, counts in group.breakdown.items():
            moving = sum(
                count for pk, count in counts.items() if pk != group.canonical_pk
            )
            if moving:
                self.stdout.write(f"      {relation}: {moving} row(s) to repoint")

    @staticmethod
    def _repointable_relations():
        """Every relation that has to move, discovered from the model

        Discovered rather than hardcoded so a relation added later cannot be
        silently skipped.  M2M relations that go through an explicit through
        model are excluded -- their through model's own FK is in this list, and
        repointing that is what actually moves the link.
        """
        relations = []
        for rel in EmailAddress._meta.related_objects:
            if rel.field.many_to_many:
                through = rel.field.remote_field.through
                if through is not None and not through._meta.auto_created:
                    continue
            relations.append(rel)
        return relations

    def _merge_group(self, canonical_pk, pks):
        """Merge one group of case variants

        One transaction per group, with the delete strictly after every
        repoint.  PROTECT on four of these FKs is the safety net: a missed
        repoint refuses to delete rather than orphaning a reference.
        """
        loser_pks = [pk for pk in pks if pk != canonical_pk]
        with transaction.atomic():
            addresses = EmailAddress.objects.select_for_update().in_bulk(pks)
            canonical = addresses[canonical_pk]
            losers = [addresses[pk] for pk in loser_pks]

            self._resolve_fields(canonical, losers)
            self._collapse_agency_emails(canonical, loser_pks)

            for rel in self._repointable_relations():
                if rel.field.many_to_many:
                    self._repoint_m2m(rel, canonical, loser_pks)
                else:
                    self._repoint_fk(rel, canonical, loser_pks)

            # Ordering is load bearing: repoint first so PROTECT is satisfied,
            # delete the losers next so their rows stop occupying the lowercased
            # address, and only then save the canonical row -- whose save()
            # lowercases it into the value a loser just vacated.
            EmailAddress.objects.filter(pk__in=loser_pks).delete()
            canonical.save()

    @staticmethod
    def _resolve_fields(canonical, losers):
        """Merge the scalar fields onto the surviving row

        status follows _decide_status when the spellings disagree.  name takes
        the first non blank, preferring the canonical row's.
        """
        decision = _decide_status([canonical] + losers)
        if decision:
            canonical.status = decision.status
        if not canonical.name:
            for loser in losers:
                if loser.name:
                    canonical.name = loser.name
                    break

    @staticmethod
    def _collapse_agency_emails(canonical, loser_pks):
        """Collapse duplicate (agency, email) links without losing a role

        One mailbox can hold several roles for one agency -- it is often both
        the primary and the appeal contact, which are separate links.  So at
        most one link survives per request type, the most specific email type
        (to, then cc) winning.  A link with request type "none" carries no role
        and is dropped when the agency has a real one for the mailbox.

        Done before the generic FK repoint because AgencyEmail has no unique
        constraint to lean on: repointing blindly would leave an agency with
        several links to the same address.
        """
        # pylint: disable=import-outside-toplevel
        # MuckRock
        from muckrock.agency.models import AgencyEmail

        links = AgencyEmail.objects.filter(email__in=[canonical.pk] + loser_pks)
        by_agency = defaultdict(lambda: defaultdict(list))
        for link in links:
            by_agency[link.agency_id][link.request_type].append(link)

        duplicates = []
        for by_type in by_agency.values():
            survivors = []
            for type_links in by_type.values():
                type_links.sort(
                    key=lambda link: (_rank(link.email_type, EMAIL_TYPE_RANK), link.pk)
                )
                survivors.append(type_links[0])
                duplicates.extend(type_links[1:])
            if any(link.request_type != "none" for link in survivors):
                duplicates.extend(
                    link for link in survivors if link.request_type == "none"
                )
                survivors = [link for link in survivors if link.request_type != "none"]
            for survivor in survivors:
                if survivor.email_id != canonical.pk:
                    survivor.email = canonical
                    survivor.save()

        if duplicates:
            AgencyEmail.objects.filter(pk__in=[link.pk for link in duplicates]).delete()

    @staticmethod
    def _repoint_fk(rel, canonical, loser_pks):
        """Point a foreign key at the surviving row"""
        rel.related_model.objects.filter(**{f"{rel.field.name}__in": loser_pks}).update(
            **{rel.field.name: canonical}
        )

    @staticmethod
    def _repoint_m2m(rel, canonical, loser_pks):
        """Move M2M links to the surviving row, deduping as we go

        A row that held two variants must end with one entry, not two.
        """
        model = rel.related_model
        field_name = rel.field.name
        holders = model.objects.filter(**{f"{field_name}__in": loser_pks}).distinct()
        for holder in holders:
            manager = getattr(holder, field_name)
            manager.remove(*loser_pks)
            manager.add(canonical)

    def _lowercase_remaining(self, dry_run, groups):
        """Lowercase rows that need no merge, reporting how many

        Rows in a collision group are left out.  A merged group is already
        lowercase, so counting it only inflated the dry run's report; a group
        that failed to merge must stay as it is, since lowercasing its rows
        would break the unique index and abort the run.
        """
        grouped = [pk for group in groups for pk in group.pks]
        remaining = EmailAddress.objects.exclude(email=Lower("email")).exclude(
            pk__in=grouped
        )
        count = remaining.count()
        if count and not dry_run:
            remaining.update(email=Lower("email"))
        return count
