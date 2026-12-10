"""
Tests for the classifing of new communications
"""

# Django
from django.test import TestCase

# Standard Library
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

# Third Party
from constance.test import override_config

# MuckRock
from muckrock.core.factories import UserFactory
from muckrock.foia.factories import (
    FOIACommunicationFactory,
    FOIAFileFactory,
    FOIARequestFactory,
)
from muckrock.foia.tasks import classify_status, gloo_context
from muckrock.gloo.app.process_request import CONTEXT_MESSAGES
from muckrock.task.factories import ResponseTaskFactory


def _gloo_result(status):
    """Mock return value for the gloo classifier"""
    return (Mock(trackingNumber=None, price=None, dateEstimate=None), status)


@override_config(ENABLE_GLOO=True, USE_GLOO=True)
class TestFOIAClassify(TestCase):
    """Test the classification of a new communication"""

    @patch("asyncio.run", Mock(return_value=_gloo_result("processed")))
    def test_classifier(self):
        """Classifier should populate the fields on the response task"""
        UserFactory(username="gloo")
        comm = FOIACommunicationFactory(
            communication="Here are your responsive documents"
        )
        task = ResponseTaskFactory(communication=comm)
        classify_status.apply(args=(task.pk,), throw=True)
        task.refresh_from_db()
        assert task.predicted_status == "processed"
        assert task.resolved

    @patch("asyncio.run", Mock(return_value=_gloo_result("processed")))
    def test_classifier_does_not_reopen_closed_request(self):
        """Classifier should not reopen a request which is already closed"""
        UserFactory(username="gloo")
        comm = FOIACommunicationFactory(
            foia__status="done", communication="You're welcome!"
        )
        task = ResponseTaskFactory(communication=comm)
        classify_status.apply(args=(task.pk,), throw=True)
        task.refresh_from_db()
        comm.foia.refresh_from_db()
        assert task.predicted_status == "processed"
        assert not task.resolved
        assert comm.foia.status == "done"

    @patch("asyncio.run", Mock(return_value=_gloo_result("done")))
    def test_classifier_allows_terminal_to_terminal(self):
        """Classifier may move a closed request to another closed status"""
        UserFactory(username="gloo")
        comm = FOIACommunicationFactory(
            foia__status="partial", communication="Here are the rest of the records"
        )
        # A DocumentCloud extension would make the task wait for an upload.
        FOIAFileFactory(comm=comm, ffile__filename="records.txt")
        task = ResponseTaskFactory(communication=comm)
        classify_status.apply(args=(task.pk,), throw=True)
        task.refresh_from_db()
        comm.foia.refresh_from_db()
        assert task.resolved
        assert comm.foia.status == "done"


class TestGlooContext(TestCase):
    """Test the request history sent to gloo with a new communication"""

    def setUp(self):
        self.foia = FOIARequestFactory()
        self.start = datetime(2026, 9, 1, tzinfo=timezone.utc)

    def comm(self, day, **kwargs):
        return FOIACommunicationFactory(
            foia=self.foia, datetime=self.start + timedelta(days=day), **kwargs
        )

    def test_includes_request_status_and_earlier_messages(self):
        self.comm(0, communication="Please send the records", response=False)
        self.comm(5, communication="Request received", response=True, status="ack")
        self.comm(9, communication="Records attached", response=True, status="done")
        latest = self.comm(12, communication="Response was sent", response=True)

        context = gloo_context(latest)

        assert context.prior_status == "done"
        assert context.request_text == "Please send the records"
        assert [(m.date[:10], m.from_agency, m.text) for m in context.thread] == [
            ("2026-09-10", True, "Records attached"),
            ("2026-09-06", True, "Request received"),
        ]

    def test_ignores_later_communications(self):
        self.comm(0, communication="Please send the records", status="submitted")
        latest = self.comm(3, communication="Request received", response=True)
        self.comm(6, communication="Records attached", response=True, status="done")

        context = gloo_context(latest)

        assert context.prior_status == "submitted"
        assert context.request_text == "Please send the records"
        assert not context.thread

    def test_prior_status_skips_communications_without_one(self):
        self.comm(0, status="submitted")
        self.comm(2, status="processed")
        self.comm(4, status="")
        self.comm(6, status=None)
        latest = self.comm(8)

        assert gloo_context(latest).prior_status == "processed"

    def test_sends_only_the_latest_messages(self):
        self.comm(0, communication="Please send the records")
        for day in range(1, CONTEXT_MESSAGES + 3):
            self.comm(day, communication=f"Message {day}")
        latest = self.comm(30)

        context = gloo_context(latest)

        assert context.request_text == "Please send the records"
        assert [m.text for m in context.thread] == [
            f"Message {day}" for day in range(CONTEXT_MESSAGES + 2, 2, -1)
        ]

    def test_first_communication_has_no_context(self):
        first = self.comm(0)

        context = gloo_context(first)

        assert context.prior_status is None
        assert context.request_text == ""
        assert not context.thread

    @override_config(ENABLE_GLOO=True, USE_GLOO=False)
    @patch("asyncio.run", Mock(return_value=_gloo_result("processed")))
    @patch("muckrock.foia.tasks.process_request")
    def test_classifier_sends_context(self, mock_process):
        self.comm(0, communication="Please send the records", status="submitted")
        latest = self.comm(3, communication="Request received", response=True)
        task = ResponseTaskFactory(communication=latest)

        classify_status.apply(args=(task.pk,), throw=True)

        context = mock_process.call_args.args[2]
        assert context.prior_status == "submitted"
        assert context.request_text == "Please send the records"
