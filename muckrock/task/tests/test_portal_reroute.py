# -*- coding: utf-8 -*-
"""Tests for pointing requests already filed in a portal at it"""

# Django
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

# Standard Library
from unittest import mock

# MuckRock
from muckrock.communication.models import PortalCommunication
from muckrock.core.test_utils import RunCommitHooksMixin
from muckrock.foia.factories import FOIACommunicationFactory
from muckrock.portal.models import Portal
from muckrock.task.models import PortalTask
from muckrock.task.tests.test_repair import ChannelRepairMixin


@mock.patch("muckrock.task.tasks.submit_review_update.delay")
class TestPortalReroute(ChannelRepairMixin, RunCommitHooksMixin, TestCase):
    """A portal move that skips filing requests the portal already has"""

    def setUp(self):
        super().setUp()
        self.agency.portal = Portal.objects.create(
            url="https://pal.foia.state.gov", name="State PAL", type="other"
        )
        self.agency.save()
        self.address, self.foias, self.task = self.make_channel(
            "foiastatus@state.gov", blocked=2
        )
        self.comms = [
            FOIACommunicationFactory(foia=foia, category="n", response=False)
            for foia in self.foias
        ]
        self.filed, self.new = self.foias
        # Filed through the portal before an agency reply moved it to email
        PortalCommunication.objects.create(
            communication=FOIACommunicationFactory(foia=self.filed, response=True),
            sent_datetime=timezone.now(),
            portal=self.agency.portal,
            direction="incoming",
        )

    def move(self, **data):
        """Move both requests to the portal"""
        return self.post(
            repair_via="portal",
            channel_pks=str(self.address.pk),
            foia_pks="%d,%d" % (self.filed.pk, self.new.pk),
            **data,
        )

    def test_an_already_filed_request_moves_without_a_portal_task(self, _mock_delay):
        """It leaves the broken address but is not filed a second time"""
        self.move()
        self.filed.refresh_from_db()
        assert self.filed.portal == self.agency.portal
        assert self.filed.email is None
        assert self.filed.status == "ack"
        tasks = PortalTask.objects.all()
        assert [t.communication for t in tasks] == [self.comms[1]]

    def test_an_already_filed_request_needs_nothing_to_resend(self, _mock_delay):
        """Rerouting sends nothing, so it is not skipped for lacking a filing"""
        self.comms[0].delete()
        self.move()
        self.filed.refresh_from_db()
        assert self.filed.portal == self.agency.portal

    def test_history_on_another_portal_is_filed(self, _mock_delay):
        """An agency that switched portals has not got the request in its new one"""
        self.agency.portal = Portal.objects.create(
            url="https://securefoia.state.gov", name="State Secure", type="other"
        )
        self.agency.save()
        self.move()
        tasks = PortalTask.objects.all()
        assert sorted(t.communication_id for t in tasks) == sorted(
            c.pk for c in self.comms
        )

    def test_a_staffer_can_file_it_again(self, _mock_delay):
        """Every request gets a Portal Task, as before"""
        self.move(refile_in_portal="on")
        tasks = PortalTask.objects.all()
        assert sorted(t.communication_id for t in tasks) == sorted(
            c.pk for c in self.comms
        )

    def test_the_repair_records_the_rerouted_request(self, _mock_delay):
        """Kept apart from the resubmitted ones"""
        self.move(resolve="on")
        self.task.refresh_from_db()
        assert self.task.resolved
        repair = self.task.repairs.get()
        assert list(repair.rerouted.all()) == [self.filed]
        assert list(repair.communications.all()) == [self.comms[1]]
        assert repair.requests_updated == 2

    def test_message_says_what_was_not_filed_again(self, _mock_delay):
        """The Portal Task count covers only the request filed again"""
        response = self.move()
        message = str(list(get_messages(response.wsgi_request))[0])
        assert "Rerouted 2 requests" in message
        assert "1 Portal Task to file." in message
        assert "1 request already in the portal was not filed again." in message

    def test_history_lists_the_rerouted_request(self, _mock_delay):
        """Not counted among the resubmitted"""
        self.move()
        content = self.client.get(
            reverse("review-agency-task", kwargs={"pk": self.task.pk})
        ).content.decode()
        assert "1 request resubmitted through the portal" in content
        assert "1 switched to the portal" in content

    def test_an_email_repair_moves_a_filed_request_to_the_email(self, _mock_delay):
        """Only a portal move looks at portal history"""
        self.post(
            channel_pks=str(self.address.pk),
            foia_pks=str(self.filed.pk),
            new_email="records@state.gov",
        )
        self.filed.refresh_from_db()
        assert self.filed.email.email == "records@state.gov"
        assert self.filed.portal is None
