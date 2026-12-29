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

    def test_fax_alone_is_valid(self):
        form = ContactChangeForm(data={"new_fax": "(212) 555-0199"})
        assert form.is_valid(), form.errors
        assert form.cleaned_data["new_fax"].number.as_national == "(212) 555-0199"
        assert form.cleaned_data["new_email"] is None

    def test_email_and_fax_together_are_valid(self):
        form = ContactChangeForm(
            data={"new_email": "new@agency.gov", "new_fax": "212-555-0199"}
        )
        assert form.is_valid(), form.errors

    def test_rejects_an_invalid_fax(self):
        form = ContactChangeForm(data={"new_fax": "12345"})
        assert not form.is_valid()
        assert "valid fax" in str(form.errors["new_fax"])

    def test_rejects_a_fax_with_snail_mail(self):
        form = ContactChangeForm(data={"new_fax": "212-555-0199", "snail_mail": "on"})
        assert not form.is_valid()

    def test_rejects_a_portal_notification_address(self):
        form = ContactChangeForm(data={"new_email": "seattle@mycusthelp.net"})
        assert not form.is_valid()
        assert "portal" in str(form.errors["new_email"])


class ContactChangeMixin(ChannelRepairMixin):
    """Helpers for submitting contact changes and reading the result"""

    def change(self, **data):
        """Submit a contact change"""
        data.setdefault("contact", "true")
        return self.client.post(self.url, data)

    def primary_faxes(self):
        return [
            link.phone
            for link in self.agency.agencyphone_set.filter(
                request_type="primary", phone__type="fax"
            )
        ]

    def add_fax(self, number="212-555-0100", request_type="primary"):
        """A fax on the agency"""
        fax = PhoneNumberFactory(number=number, type="fax")
        AgencyPhoneFactory(agency=self.agency, phone=fax, request_type=request_type)
        return fax

    def primaries(self):
        return [
            link.email.email
            for link in self.agency.agencyemail_set.filter(
                request_type="primary", email_type="to"
            )
        ]


@mock.patch("muckrock.task.tasks.submit_review_update.delay")
class TestContactChange(ContactChangeMixin, RunCommitHooksMixin, TestCase):
    """Changing the primary contact from the review agency page"""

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
        assert "Primary email is now new@agency.gov (was old@agency.gov)" in message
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


@mock.patch("muckrock.task.tasks.submit_review_update.delay")
class TestPrimaryFax(ContactChangeMixin, TestCase):
    """An agency can have a primary email and a primary fax at once (#2379)"""

    def test_a_new_email_keeps_the_primary_fax(self, _mock_delay):
        self.make_channel("old@agency.gov")
        fax = self.add_fax()
        self.change(new_email="new@agency.gov")
        assert self.primaries() == ["new@agency.gov"]
        assert self.primary_faxes() == [fax]

    def test_a_new_fax_keeps_the_primary_email(self, _mock_delay):
        self.make_channel("old@agency.gov")
        old_fax = self.add_fax()
        self.change(new_fax="212-555-0199")
        assert self.primaries() == ["old@agency.gov"]
        assert [f.number.as_national for f in self.primary_faxes()] == [
            "(212) 555-0199"
        ]
        assert self.agency.agencyphone_set.get(phone=old_fax).request_type == "none"

    def test_sets_a_primary_email_and_fax_at_once(self, _mock_delay):
        self.make_channel("old@agency.gov")
        self.change(new_email="new@agency.gov", new_fax="212-555-0199")
        assert self.primaries() == ["new@agency.gov"]
        assert [f.number.as_national for f in self.primary_faxes()] == [
            "(212) 555-0199"
        ]
        repair = ReviewAgencyRepair.objects.get()
        assert repair.new_email.email == "new@agency.gov"
        assert repair.new_fax.number.as_national == "(212) 555-0199"

    def test_promotes_an_existing_fax_link(self, _mock_delay):
        self.make_channel("old@agency.gov")
        fax = self.add_fax(request_type="none")
        self.change(new_fax=fax.number.as_national)
        links = self.agency.agencyphone_set.filter(phone=fax)
        assert [link.request_type for link in links] == ["primary"]

    def test_a_fax_change_is_recorded_on_the_agency_task_only(self, _mock_delay):
        """The primary email's task is untouched when only the fax changes"""
        _address, _foias, channel_task = self.make_channel("old@agency.gov")
        agency_task = ReviewAgencyTaskFactory(
            agency=self.agency, source="staff", resolved=False
        )
        self.add_fax()
        response = self.change(new_email="old@agency.gov", new_fax="212-555-0199")

        repair = ReviewAgencyRepair.objects.get()
        assert repair.new_email is None
        assert repair.before["primary_faxes"] == ["(212) 555-0100"]
        assert set(repair.tasks.all()) == {agency_task}
        assert channel_task not in repair.tasks.all()
        message = " ".join(str(m) for m in get_messages(response.wsgi_request))
        assert "Primary fax is now (212) 555-0199 (was (212) 555-0100)" in message
        assert "Primary email" not in message

    def test_the_current_fax_is_not_recorded(self, _mock_delay):
        self.make_channel("old@agency.gov")
        fax = self.add_fax()
        self.change(new_fax=fax.number.as_national)
        assert not ReviewAgencyRepair.objects.exists()

    def test_history_shows_the_new_fax(self, _mock_delay):
        _address, _foias, _task = self.make_channel("old@agency.gov")
        agency_task = ReviewAgencyTaskFactory(
            agency=self.agency, source="staff", resolved=False
        )
        self.add_fax()
        self.change(new_fax="212-555-0199")
        response = self.client.get(
            reverse("review-agency-task", kwargs={"pk": agency_task.pk})
        )
        content = response.content.decode()
        start = content.index("review-agency-history")
        readout = content[start : content.index("review-agency-summary", start)]
        assert "Primary fax: <code>(212) 555-0100</code>" in readout
        assert "Fax: <code>(212) 555-0199</code>" in readout
        assert "old@agency.gov" not in readout

    def test_page_shows_the_primary_fax(self, _mock_delay):
        self.make_channel("old@agency.gov")
        self.add_fax()
        content = self.client.get(self.url).content.decode()
        start = content.index('id="change-contact"')
        section = content[start : content.index("</section>", start)]
        assert "(212) 555-0100" in section
        assert "used when the email fails" in section

    def test_page_does_not_offer_a_broken_fax_as_the_fallback(self, _mock_delay):
        self.make_channel("old@agency.gov")
        fax = self.add_fax()
        fax.status = "error"
        fax.save()
        content = self.client.get(self.url).content.decode()
        assert "used when the email fails" not in content

    def test_a_broken_fax_is_saved_with_one_warning(self, _mock_delay):
        """Saying it was saved, so the warning does not read as a refusal"""
        self.make_channel("old@agency.gov")
        broken = PhoneNumberFactory(number="212-555-0177", type="fax", status="error")
        response = self.change(new_fax=broken.number.as_national)
        assert self.primary_faxes() == [broken]
        sent = list(get_messages(response.wsgi_request))
        assert [m.level_tag for m in sent] == ["warning"]
        assert str(sent[0]).startswith(self.agency.name + ": Saved. ")
        assert (
            "Primary fax is now (212) 555-0177 (was none), but it is flagged as "
            "broken, so requests will not be faxed to it until its error is "
            "cleared in the admin." in str(sent[0])
        )

    def test_no_warning_for_a_working_fax(self, _mock_delay):
        self.make_channel("old@agency.gov")
        response = self.change(new_fax="212-555-0199")
        assert not [
            m for m in get_messages(response.wsgi_request) if m.level_tag == "warning"
        ]

    def test_page_lists_the_broken_faxes_for_the_form(self, _mock_delay):
        self.make_channel("old@agency.gov")
        fax = self.add_fax(request_type="none")
        fax.status = "error"
        fax.save()
        self.add_fax(number="212-555-0101")
        content = self.client.get(self.url).content.decode()
        assert '"broken_faxes": ["+12125550100"]' in content

    def test_legacy_fax_update_replaces_the_primary_email(self, _mock_delay):
        """The legacy form's fax means "fax them instead", not "fax them too" """
        address, foias, task = self.make_channel("old@agency.gov", blocked=1)
        fax = PhoneNumberFactory(type="fax")
        task.update_contact(fax, foias, True, False)
        assert self.agency.agencyemail_set.get(email=address).request_type == "none"
        foias[0].refresh_from_db()
        assert (foias[0].email, foias[0].fax) == (None, fax)

    def test_moved_requests_get_the_agency_fax_for_a_broken_one(self, _mock_delay):
        address, foias, _task = self.make_channel("old@agency.gov", blocked=2)
        agency_fax = PhoneNumberFactory(type="fax")
        AgencyPhoneFactory(agency=self.agency, phone=agency_fax, request_type="primary")
        broken, good = foias
        broken.fax = PhoneNumberFactory(type="fax", status="error")
        broken.save()
        good.fax = PhoneNumberFactory(type="fax")
        good.save()
        own_fax = good.fax
        self.post(
            new_email="new@agency.gov",
            channel_pks=str(address.pk),
            foia_pks="%d,%d" % (broken.pk, good.pk),
        )
        broken.refresh_from_db()
        good.refresh_from_db()
        assert broken.email.email == "new@agency.gov"
        assert broken.fax == agency_fax
        # A working fax on the request is left alone
        assert good.fax == own_fax
