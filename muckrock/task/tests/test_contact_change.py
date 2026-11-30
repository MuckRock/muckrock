# -*- coding: utf-8 -*-
"""
Tests for changing an agency's contact info on the review agency page

Fixing the contact is its own action, separate from resending requests: it
moves nothing and sends nothing (#2377).
"""

# Django
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

# Standard Library
from unittest import mock

# MuckRock
from muckrock.communication.factories import EmailAddressFactory, PhoneNumberFactory
from muckrock.communication.models import EmailAddress
from muckrock.core.factories import AgencyEmailFactory, AgencyPhoneFactory
from muckrock.core.test_utils import RunCommitHooksMixin
from muckrock.task.factories import ReviewAgencyTaskFactory
from muckrock.task.forms import ContactChangeForm
from muckrock.task.models import ReviewAgencyRepair
from muckrock.task.tests.test_repair import ChannelRepairMixin


class TestContactChangeForm(TestCase):
    """Validation rules for the contact form"""

    def test_new_email_resolves_through_fetch(self):
        """A mixed case address lands on the existing row"""
        existing = EmailAddress.objects.fetch("foia@agency.gov")
        form = ContactChangeForm(data={"new_email": "FOIA@Agency.gov"})
        assert form.is_valid(), form.errors
        assert form.cleaned_data["new_email"] == existing

    def test_requires_an_address_or_snail_mail(self):
        assert not ContactChangeForm(data={}).is_valid()

    def test_snail_mail_alone_is_valid(self):
        form = ContactChangeForm(data={"snail_mail": "on"})
        assert form.is_valid(), form.errors

    def test_rejects_an_address_with_snail_mail(self):
        """Either one or the other, not both"""
        form = ContactChangeForm(
            data={"new_email": "new@agency.gov", "snail_mail": "on"}
        )
        assert not form.is_valid()

    def test_rejects_a_portal_notification_address(self):
        form = ContactChangeForm(data={"new_email": "seattle@mycusthelp.net"})
        assert not form.is_valid()
        assert "portal" in str(form.errors["new_email"])


@mock.patch("muckrock.task.tasks.submit_review_update.delay")
class TestContactChange(ChannelRepairMixin, RunCommitHooksMixin, TestCase):
    """Changing the primary contact from the review agency page"""

    def change(self, **data):
        """Submit a contact change"""
        data.setdefault("contact", "true")
        return self.client.post(self.url, data)

    def primaries(self):
        return [
            link.email.email
            for link in self.agency.agencyemail_set.filter(
                request_type="primary", email_type="to"
            )
        ]

    def test_replaces_the_primary_email(self, _mock_delay):
        address, _foias, _task = self.make_channel("old@agency.gov")
        self.change(new_email="new@agency.gov")
        assert self.primaries() == ["new@agency.gov"]
        assert self.agency.agencyemail_set.get(email=address).request_type == "none"

    def test_moves_no_requests_and_sends_nothing(self, mock_delay):
        address, foias, _task = self.make_channel("old@agency.gov", blocked=2)
        self.change(new_email="new@agency.gov")
        self.run_commit_hooks()
        for foia in foias:
            foia.refresh_from_db()
            assert foia.email == address
        mock_delay.assert_not_called()

    def test_resolves_no_task(self, _mock_delay):
        _address, _foias, task = self.make_channel("old@agency.gov")
        self.change(new_email="new@agency.gov")
        task.refresh_from_db()
        assert not task.resolved
        assert task.repair_outcome is None

    def test_promotes_an_existing_link(self, _mock_delay):
        """An address already on file is promoted, not linked a second time"""
        self.make_channel("old@agency.gov")
        existing = EmailAddressFactory(email="new@agency.gov")
        AgencyEmailFactory(
            agency=self.agency, email=existing, request_type="none", email_type="none"
        )
        self.change(new_email="new@agency.gov")
        link = self.agency.agencyemail_set.get(email=existing)
        assert (link.request_type, link.email_type) == ("primary", "to")

    def test_snail_mail_clears_the_primary_email_and_fax(self, _mock_delay):
        self.make_channel("old@agency.gov")
        fax = PhoneNumberFactory(type="fax")
        AgencyPhoneFactory(agency=self.agency, phone=fax, request_type="primary")
        self.change(snail_mail="on")
        assert self.primaries() == []
        assert self.agency.agencyphone_set.get(phone=fax).request_type == "none"
        repair = ReviewAgencyRepair.objects.get()
        assert repair.snail_mail is True
        assert repair.new_email is None

    def test_is_recorded_as_a_contact_only_change(self, _mock_delay):
        address, _foias, channel_task = self.make_channel("old@agency.gov")
        agency_task = ReviewAgencyTaskFactory(
            agency=self.agency, source="staff", resolved=False
        )
        other, _other_foias, other_task = self.make_channel(
            "other@agency.gov", request_type="none"
        )
        self.change(new_email="new@agency.gov")

        repair = ReviewAgencyRepair.objects.get()
        assert repair.user == self.user
        assert repair.new_email.email == "new@agency.gov"
        assert repair.agency_info_updated is True
        assert repair.requests_updated == 0
        assert repair.followup_sent is False
        assert repair.contact_only
        assert repair.before["primary_emails"] == ["old@agency.gov"]
        assert [c["email"] for c in repair.before["channels"]] == [address.email]
        # The task on the replaced primary and the agency level task, not
        # a task on some other channel
        assert set(repair.tasks.all()) == {channel_task, agency_task}
        assert other_task not in repair.tasks.all()
        assert other.email not in str(repair.before)

    def test_the_current_primary_is_not_recorded(self, _mock_delay):
        """Submitting the address the agency already uses changes nothing"""
        self.make_channel("old@agency.gov")
        response = self.change(new_email="old@agency.gov")
        assert not ReviewAgencyRepair.objects.exists()
        messages = " ".join(str(m) for m in get_messages(response.wsgi_request))
        assert "Nothing changed" in messages

    def test_returns_to_the_agency_page_with_what_it_did(self, _mock_delay):
        self.make_channel("old@agency.gov", blocked=2)
        response = self.change(new_email="new@agency.gov")
        assert response.status_code == 302
        assert response.url == self.url
        message = " ".join(str(m) for m in get_messages(response.wsgi_request))
        assert "Primary contact is now new@agency.gov (was old@agency.gov)" in message
        assert "No requests were moved or resent" in message

    def test_invalid_submission_changes_nothing(self, _mock_delay):
        self.make_channel("old@agency.gov")
        response = self.change(new_email="seattle@mycusthelp.net")
        assert response.status_code == 200
        assert self.primaries() == ["old@agency.gov"]
        assert not ReviewAgencyRepair.objects.exists()

    def test_history_says_no_requests_moved(self, _mock_delay):
        _address, _foias, task = self.make_channel("old@agency.gov")
        self.change(new_email="new@agency.gov")
        response = self.client.get(
            reverse("review-agency-task", kwargs={"pk": task.pk})
        )
        content = response.content.decode()
        start = content.index("review-agency-history")
        readout = content[start : content.index("review-agency-summary", start)]
        assert "Primary contact changed" in readout
        assert "no requests moved or resent" in readout
        assert "old@agency.gov" in readout
        assert "new@agency.gov" in readout

    def test_page_warns_when_the_primary_is_broken(self, _mock_delay):
        self.make_channel("old@agency.gov")
        content = self.client.get(self.url).content.decode()
        assert 'id="change-contact"' in content
        assert "The primary email is broken." in content

    def test_page_does_not_warn_about_a_healthy_primary(self, _mock_delay):
        address, _foias, _task = self.make_channel("old@agency.gov")
        address.status = "good"
        address.save()
        content = self.client.get(self.url).content.decode()
        assert 'id="change-contact"' in content
        assert "The primary email is broken." not in content
