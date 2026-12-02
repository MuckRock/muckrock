# -*- coding: utf-8 -*-
"""
Tests for the communication app's management commands
"""

# Django
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

# Standard Library
from datetime import timedelta
from io import StringIO
from unittest import mock

# MuckRock
from muckrock.communication.factories import (
    EmailAddressFactory,
    EmailCommunicationFactory,
)
from muckrock.communication.management.commands import merge_email_addresses
from muckrock.communication.models import EmailAddress, EmailError, EmailOpen, Source
from muckrock.core.factories import AgencyEmailFactory, AgencyFactory, UserFactory
from muckrock.crowdsource.factories import CrowdsourceFactory
from muckrock.foia.factories import FOIARequestFactory


def make_variants(*emails):
    """Create rows carrying mixed case, bypassing the model's normalization

    EmailAddress.save() lowercases the address, so these rows cannot be built
    through the factory or save().  bulk_create skips save(), which is exactly
    how the pre-normalization rows we need to merge got into the database.
    """
    return EmailAddress.objects.bulk_create(
        [EmailAddress(email=email) for email in emails]
    )


def days_ago(days):
    """A timestamp the given number of days in the past"""
    return timezone.now() - timedelta(days=days)


def bounce(address, when):
    """Record a bounce for an address, as the mailgun webhook does"""
    EmailError.objects.create(
        email=EmailCommunicationFactory(),
        datetime=when,
        recipient=address,
        code="550",
        error="mailbox unavailable",
        event="failed",
        reason="bounce",
    )


def reply_from(address, when):
    """Record an incoming email sent from an address"""
    EmailCommunicationFactory(from_email=address, sent_datetime=when)


def open_by(address, when):
    """Record an open of one of our emails by an address"""
    EmailOpen.objects.create(
        email=EmailCommunicationFactory(),
        datetime=when,
        event="opened",
        recipient=address,
    )


class MergeEmailAddressesTestCase(TestCase):
    """Base for merge_email_addresses command tests"""

    def call(self, *args):
        """Run the command, returning its stdout"""
        out = StringIO()
        call_command("merge_email_addresses", *args, stdout=out)
        return out.getvalue()


class TestMergeSurvivorChoice(MergeEmailAddressesTestCase):
    """Test which row merge_email_addresses keeps from each group"""

    def test_merges_case_variants(self):
        """Three rows differing only by case collapse to one

        Nothing references any of them, so the pk tie-break decides.  The
        survivor comes out lowercased whatever spelling it went in with --
        save() does that, so the command needs no canonical-spelling rule.
        """
        first, second, third = make_variants(
            "FOIPAQUESTIONS@fbi.gov",
            "foipaquestions@fbi.gov",
            "FOIPAQuestions@fbi.gov",
        )
        self.call()
        assert EmailAddress.objects.filter(pk__in=[second.pk, third.pk]).count() == 0
        first.refresh_from_db()
        assert first.email == "foipaquestions@fbi.gov"

    def test_survivor_is_lowercased_when_no_member_is(self):
        """A group with no lowercase member still ends up normalized"""
        first, second = make_variants("MIXED@fbi.gov", "Mixed@fbi.gov")
        self.call()
        assert EmailAddress.objects.filter(pk=second.pk).count() == 0
        first.refresh_from_db()
        assert first.email == "mixed@fbi.gov"

    def test_most_referenced_row_survives(self):
        """The row the most rows already point at is the canonical one

        Reference count measures how established a row actually is, where pk
        age only proxies for it.  Keeping the heaviest row also means the
        fewest references have to move, which shrinks the transaction and the
        surface where a PROTECT failure can bite.
        """
        first, second, third = make_variants("Aa@fbi.gov", "aa@fbi.gov", "aA@fbi.gov")
        FOIARequestFactory.create_batch(2, email=first)
        FOIARequestFactory.create_batch(5, email=second)
        FOIARequestFactory.create_batch(1, email=third)
        self.call()
        assert EmailAddress.objects.filter(pk__in=[first.pk, third.pk]).count() == 0
        second.refresh_from_db()
        assert second.email == "aa@fbi.gov"

    def test_blocked_requests_sum_onto_survivor(self):
        """Requests routed at any variant end up on the surviving row"""
        first, second, third = make_variants("Ba@fbi.gov", "ba@fbi.gov", "bA@fbi.gov")
        FOIARequestFactory.create_batch(2, email=first)
        FOIARequestFactory.create_batch(5, email=second)
        FOIARequestFactory.create_batch(1, email=third)
        self.call()
        second.refresh_from_db()
        assert second.foias.count() == 8

    def test_references_are_counted_across_relation_types(self):
        """A row's weight is every kind of reference, not just requests

        Two agency links plus an error and an open outweigh three requests, so
        the rubric cannot just look at the relation that is easiest to count.
        """
        light, heavy = make_variants("Ca@fbi.gov", "ca@fbi.gov")
        FOIARequestFactory.create_batch(3, email=light)
        AgencyEmailFactory(agency=AgencyFactory(), email=heavy)
        AgencyEmailFactory(agency=AgencyFactory(), email=heavy)
        comm = EmailCommunicationFactory()
        EmailError.objects.create(
            email=comm,
            datetime=timezone.now(),
            recipient=heavy,
            code="550",
            error="no such mailbox",
            event="failed",
            reason="bounce",
        )
        EmailOpen.objects.create(
            email=comm, datetime=timezone.now(), event="opened", recipient=heavy
        )
        self.call()
        assert EmailAddress.objects.filter(pk=light.pk).count() == 0
        heavy.refresh_from_db()
        assert heavy.email == "ca@fbi.gov"

    def test_ties_break_on_lowest_pk(self):
        """Equal weight falls back to the oldest row, deterministically

        Pinned so the canonical choice never depends on row ordering, which
        would make a dry-run report stop predicting the real run.
        """
        first, second = make_variants("Da@fbi.gov", "da@fbi.gov")
        FOIARequestFactory.create_batch(2, email=first)
        FOIARequestFactory.create_batch(2, email=second)
        self.call()
        assert EmailAddress.objects.filter(pk=second.pk).count() == 0
        first.refresh_from_db()
        assert first.email == "da@fbi.gov"

    def test_unreferenced_group_falls_back_to_lowest_pk(self):
        """With nothing pointing anywhere, the oldest row wins"""
        first, second = make_variants("Ea@fbi.gov", "ea@fbi.gov")
        self.call()
        assert EmailAddress.objects.filter(pk=second.pk).count() == 0
        assert EmailAddress.objects.filter(pk=first.pk).exists()


class TestMergeRunBehavior(MergeEmailAddressesTestCase):
    """Test merge_email_addresses reporting, dry runs and reruns"""

    def test_report_names_the_weight_behind_the_choice(self):
        """The dry-run report has to say why a row was kept

        The report is the review artifact; a bare "keeping pk=N" is not
        reviewable without the number that drove it.
        """
        light, heavy = make_variants("Fa@fbi.gov", "fa@fbi.gov")
        FOIARequestFactory.create_batch(1, email=light)
        FOIARequestFactory.create_batch(4, email=heavy)
        output = self.call("--dry-run")
        assert "4 reference" in output

    def test_dry_run_writes_nothing(self):
        """--dry-run reports the same groups and changes no rows"""
        make_variants("Jj@fbi.gov", "jj@fbi.gov", "jJ@fbi.gov")
        before = set(EmailAddress.objects.values_list("pk", "email", "status", "name"))
        output = self.call("--dry-run")
        after = set(EmailAddress.objects.values_list("pk", "email", "status", "name"))
        assert before == after
        assert "jj@fbi.gov" in output

    def test_rerun_is_a_noop(self):
        """Running again after a successful merge changes nothing"""
        make_variants("K@fbi.gov", "k@fbi.gov")
        self.call()
        before = set(EmailAddress.objects.values_list("pk", "email", "status", "name"))
        self.call()
        after = set(EmailAddress.objects.values_list("pk", "email", "status", "name"))
        assert before == after

    def test_non_colliding_rows_are_lowercased_but_kept(self):
        """A row with no collision survives, lowercased"""
        (only,) = make_variants("Lonely@fbi.gov")
        self.call()
        only.refresh_from_db()
        assert only.email == "lonely@fbi.gov"
        assert EmailAddress.objects.filter(pk=only.pk).exists()

    def test_dry_run_counts_only_rows_outside_the_merge(self):
        """The dry run predicts the real run's lowercase count

        Rows in a collision group are merged away or lowercased by the merge
        itself; counting them too made the dry run report 637 where the real
        run lowercased 501.
        """
        make_variants("Pair@fbi.gov", "pair@fbi.gov", "Solo@fbi.gov")
        assert "1 non-colliding row(s) lowercased" in self.call("--dry-run")
        assert "1 non-colliding row(s) lowercased" in self.call()

    def test_a_failed_group_is_left_alone(self):
        """A group that failed to merge is not lowercased into a collision

        Lowercasing both rows of an unmerged pair would break the unique
        index and abort the whole run.
        """
        upper, lower = make_variants("Fail@fbi.gov", "fail@fbi.gov")
        with mock.patch.object(
            merge_email_addresses.Command,
            "_merge_group",
            side_effect=RuntimeError("boom"),
        ):
            output = self.call()
        assert "1 failed" in output
        upper.refresh_from_db()
        lower.refresh_from_db()
        assert upper.email == "Fail@fbi.gov"

    def test_already_lowercase_untouched(self):
        """An already normalized row is left completely alone"""
        address = EmailAddressFactory(email="fine@fbi.gov", name="Fine")
        self.call()
        address.refresh_from_db()
        assert address.email == "fine@fbi.gov"
        assert address.name == "Fine"


class TestMergeFieldsAndRelations(MergeEmailAddressesTestCase):
    """Test how merge_email_addresses combines fields and moves references"""

    def test_name_takes_the_surviving_rows_name_when_it_has_one(self):
        """The surviving row's own name wins"""
        upper, lower = make_variants("C@fbi.gov", "c@fbi.gov")
        EmailAddress.objects.filter(pk=upper.pk).update(name="Survivor")
        EmailAddress.objects.filter(pk=lower.pk).update(name="Other")
        self.call()
        upper.refresh_from_db()
        assert upper.name == "Survivor"

    def test_name_falls_back_to_variant(self):
        """A blank canonical name takes the first non-blank variant name"""
        upper, lower = make_variants("D@fbi.gov", "d@fbi.gov")
        EmailAddress.objects.filter(pk=upper.pk).update(name="")
        EmailAddress.objects.filter(pk=lower.pk).update(name="Fallback")
        self.call()
        upper.refresh_from_db()
        assert upper.name == "Fallback"

    def test_agency_email_links_collapse(self):
        """Duplicate (agency, email) links collapse, most specific kept"""
        upper, lower = make_variants("E@fbi.gov", "e@fbi.gov")
        agency = AgencyFactory()
        AgencyEmailFactory(
            agency=agency, email=upper, request_type="none", email_type="none"
        )
        AgencyEmailFactory(
            agency=agency, email=lower, request_type="primary", email_type="to"
        )
        self.call()
        links = agency.agencyemail_set.filter(email=upper)
        assert links.count() == 1
        link = links.get()
        assert link.request_type == "primary"
        assert link.email_type == "to"

    def test_primary_and_appeal_links_both_survive(self):
        """One mailbox can be an agency's primary and appeal contact

        Those are two links with different request types.  Collapsing them
        into one would leave the agency with no appeal email, and appeals
        would fall back to fax or mail.
        """
        upper, lower = make_variants("Appeal@fbi.gov", "appeal@fbi.gov")
        agency = AgencyFactory()
        AgencyEmailFactory(
            agency=agency, email=upper, request_type="primary", email_type="to"
        )
        AgencyEmailFactory(
            agency=agency, email=lower, request_type="appeal", email_type="to"
        )
        self.call()
        roles = sorted(
            agency.agencyemail_set.filter(email__in=[upper.pk, lower.pk]).values_list(
                "email", "request_type", "email_type"
            )
        )
        assert roles == [(upper.pk, "appeal", "to"), (upper.pk, "primary", "to")]

    def test_roles_on_the_surviving_row_are_kept(self):
        """Links that already sat on one row are not collapsed by the merge

        The agency never linked the other spelling; the merge still must not
        cost it the appeal role it already had on the surviving row.
        """
        upper, lower = make_variants("Same@fbi.gov", "same@fbi.gov")
        FOIARequestFactory.create_batch(3, email=upper)
        agency = AgencyFactory()
        AgencyEmailFactory(
            agency=agency, email=upper, request_type="primary", email_type="to"
        )
        AgencyEmailFactory(
            agency=agency, email=upper, request_type="appeal", email_type="to"
        )
        self.call()
        roles = sorted(
            agency.agencyemail_set.filter(email__in=[upper.pk, lower.pk]).values_list(
                "request_type", "email_type"
            )
        )
        assert roles == [("appeal", "to"), ("primary", "to")]

    def test_same_request_type_keeps_the_most_specific_link(self):
        """Within one request type, to beats cc for the same mailbox"""
        upper, lower = make_variants("Cc@fbi.gov", "cc@fbi.gov")
        agency = AgencyFactory()
        AgencyEmailFactory(
            agency=agency, email=upper, request_type="primary", email_type="cc"
        )
        AgencyEmailFactory(
            agency=agency, email=lower, request_type="primary", email_type="to"
        )
        self.call()
        roles = list(
            agency.agencyemail_set.filter(email__in=[upper.pk, lower.pk]).values_list(
                "request_type", "email_type"
            )
        )
        assert roles == [("primary", "to")]

    def test_m2m_repoints_dedupe(self):
        """A communication holding two variants ends with one entry"""
        upper, lower = make_variants("F@fbi.gov", "f@fbi.gov")
        comm = EmailCommunicationFactory()
        comm.to_emails.set([upper, lower])
        comm.cc_emails.set([upper, lower])
        self.call()
        assert list(comm.to_emails.all()) == [upper]
        assert list(comm.cc_emails.all()) == [upper]

    def test_protected_relations_repoint(self):
        """Error, open, source and from_email rows all move to the survivor"""
        upper, lower = make_variants("G@fbi.gov", "g@fbi.gov")
        # Weight the survivor deliberately, so the protected rows below sit on
        # the losing row and genuinely have to move.
        FOIARequestFactory.create_batch(9, email=upper)
        comm = EmailCommunicationFactory(from_email=lower)
        EmailError.objects.create(
            email=comm,
            datetime=timezone.now(),
            recipient=lower,
            code="550",
            error="mailbox unavailable",
            event="failed",
            reason="bounce",
        )
        EmailOpen.objects.create(
            email=comm, datetime=timezone.now(), event="opened", recipient=lower
        )
        Source.objects.create(
            datetime=timezone.now(),
            user=UserFactory(),
            type="user",
            email_address=lower,
        )
        self.call()
        comm.refresh_from_db()
        assert comm.from_email == upper
        assert upper.errors.count() == 1
        assert upper.opens.count() == 1
        assert upper.sources.count() == 1

    def test_foia_cc_emails_repoint_and_dedupe(self):
        """A request cc'ing two variants ends with one"""
        upper, lower = make_variants("H@fbi.gov", "h@fbi.gov")
        foia = FOIARequestFactory()
        foia.cc_emails.set([upper, lower])
        self.call()
        assert list(foia.cc_emails.all()) == [upper]

    def test_crowdsource_submission_emails_repoint(self):
        """Crowdsource submission emails move to the survivor"""
        upper, lower = make_variants("I@fbi.gov", "i@fbi.gov")
        crowdsource = CrowdsourceFactory()
        crowdsource.submission_emails.set([upper, lower])
        self.call()
        assert list(crowdsource.submission_emails.all()) == [upper]


class TestMergeStatus(MergeEmailAddressesTestCase):
    """Test how merge_email_addresses settles spellings that disagree on status

    A mailbox is one mailbox whatever its case, so the merged row needs one
    status.  Only a bounce is evidence of failure: both code paths that mark
    an address as error record one.  The newest evidence wins -- a bounce
    against a reply from the address or an open of our mail.

    Each test starts the surviving row on the opposite of the expected status,
    so neither "keep the survivor's status" nor "error always wins" passes.
    """

    def make_mixed(self, local, survivor_status):
        """Two spellings of one mailbox that disagree, survivor first"""
        survivor, other = make_variants(f"{local.upper()}@fbi.gov", f"{local}@fbi.gov")
        FOIARequestFactory.create_batch(3, email=survivor)
        other_status = "good" if survivor_status == "error" else "error"
        EmailAddress.objects.filter(pk=survivor.pk).update(status=survivor_status)
        EmailAddress.objects.filter(pk=other.pk).update(status=other_status)
        return survivor, other

    def test_error_with_no_bounce_record_does_not_win(self):
        """An error flag with no bounce behind it is not evidence"""
        survivor, _other = self.make_mixed("noproof", survivor_status="error")
        self.call()
        survivor.refresh_from_db()
        assert survivor.status == "good"

    def test_reply_after_the_last_bounce_means_working(self):
        """A mailbox that wrote to us after it bounced is working"""
        survivor, other = self.make_mixed("revived", survivor_status="error")
        bounce(survivor, days_ago(400))
        reply_from(other, days_ago(30))
        self.call()
        survivor.refresh_from_db()
        assert survivor.status == "good"

    def test_open_after_the_last_bounce_means_working(self):
        """An open of our mail after the bounce also counts"""
        survivor, other = self.make_mixed("opened", survivor_status="error")
        bounce(survivor, days_ago(60))
        open_by(other, days_ago(1))
        self.call()
        survivor.refresh_from_db()
        assert survivor.status == "good"

    def test_bounce_after_the_last_sign_of_life_means_error(self):
        """A recent bounce on the lowercase row outranks older activity

        Since #2273 the bounce webhook records the lowercase row, while the
        request still points at a capitalized row marked good.  That bounce is
        the newest thing known about the mailbox.
        """
        survivor, other = self.make_mixed("dead", survivor_status="good")
        open_by(survivor, days_ago(30))
        bounce(other, days_ago(1))
        self.call()
        survivor.refresh_from_db()
        assert survivor.status == "error"

    def test_bounce_with_no_sign_of_life_means_error(self):
        """A bounce with nothing after it is still a dead mailbox"""
        survivor, other = self.make_mixed("silent", survivor_status="good")
        bounce(other, days_ago(10))
        self.call()
        survivor.refresh_from_db()
        assert survivor.status == "error"

    def test_agreeing_spellings_keep_their_status(self):
        """Only disagreement is settled

        A mailbox errored under every spelling stays errored, even with no
        bounce record behind it.
        """
        upper, lower = make_variants("Agree@fbi.gov", "agree@fbi.gov")
        EmailAddress.objects.filter(pk__in=[upper.pk, lower.pk]).update(status="error")
        self.call()
        assert EmailAddress.objects.get(email="agree@fbi.gov").status == "error"

    def test_dry_run_reports_the_status_decision(self):
        """The dry-run report shows how a disagreement will be settled"""
        _survivor, other = self.make_mixed("report", survivor_status="good")
        bounce(other, days_ago(400))
        output = self.call("--dry-run")
        assert "status: error + good -> error" in output
