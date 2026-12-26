"""
Tests for Tasks views
"""

# Django
from django.conf import settings
from django.db import connection, reset_queries
from django.test import Client, RequestFactory, TestCase, tag
from django.urls import reverse

# Standard Library
import logging
from unittest import mock

# MuckRock
from muckrock.agency.forms import AgencyForm
from muckrock.communication.models import Check
from muckrock.core.factories import AgencyFactory, UserFactory
from muckrock.core.test_utils import (
    http_get_response,
    http_post_response,
    mock_middleware,
)
from muckrock.core.views import MRFilterListView
from muckrock.foia.codes import CODES
from muckrock.foia.factories import (
    FOIAComposerFactory,
    FOIAFileFactory,
    FOIARequestFactory,
)
from muckrock.task.factories import (
    FlaggedTaskFactory,
    NewAgencyTaskFactory,
    NewPortalTaskFactory,
    OrphanTaskFactory,
    PortalTaskFactory,
    ProjectReviewTaskFactory,
    ResponseTaskFactory,
    ReviewAgencyTaskFactory,
    SnailMailTaskFactory,
)
from muckrock.task.forms import FlaggedTaskForm, ProjectReviewTaskForm
from muckrock.task.models import (
    BlacklistDomain,
    MultiRequestTask,
    NewAgencyTask,
    OrphanTask,
    SnailMailTask,
)
from muckrock.task.views import (
    FlaggedTaskList,
    MultiRequestTaskList,
    NewPortalTaskList,
    PortalTaskList,
    ProjectReviewTaskList,
    ResponseTaskList,
    ReviewAgencyTaskList,
    TaskList,
)

mock_send = mock.Mock()


def n_plus_one_query(client, url, factory):
    """Should make the same number of SQL queries regardless of amount of data"""

    def make_request():
        num_queries = 0
        try:
            settings.DEBUG = True
            response = client.get(url)
            assert response.status_code == 200
            num_queries = len(connection.queries)
        finally:
            settings.DEBUG = False
            reset_queries()
        return num_queries

    reset_queries()
    single_num_queries = make_request()

    factory.create_batch(3)
    multiple_num_queries = make_request()

    assert single_num_queries == multiple_num_queries


@mock.patch("muckrock.message.notifications.SlackNotification.send", mock_send)
class TaskListViewTests(TestCase):
    """Test that the task list view resolves and renders correctly."""

    def setUp(self):
        self.url = reverse("response-task-list")
        self.view = ResponseTaskList.as_view()
        self.user = UserFactory(is_staff=True)
        self.task = ResponseTaskFactory()

    def test_login_required(self):
        response = http_get_response(self.url, self.view, follow=True)
        assert response.status_code == 302
        assert response.url == "/accounts/login/?next=%s" % self.url

    def test_not_staff_not_ok(self):
        response = http_get_response(self.url, self.view, UserFactory(), follow=True)
        assert response.status_code == 302
        assert response.url == "/accounts/login/?next=%s" % self.url

    def test_staff_ok(self):
        response = http_get_response(self.url, self.view, self.user, follow=True)
        assert response.status_code == 200, (
            "Should respond to staff requests for task list page with 200."
            " Actually responds with %d" % response.status_code
        )

    def test_class_inheritance(self):
        actual = TaskList.__bases__
        expected = MRFilterListView().__class__
        assert (
            expected in actual
        ), "Task list should inherit from MRFilterListView class"

    def test_render_task_list(self):
        """The list should have rendered task widgets in its object_list
        context variable"""
        response = http_get_response(self.url, self.view, self.user, follow=True)
        obj_list = response.context_data["object_list"]
        assert obj_list, "Object list should not be empty."


class RequestTaskListTests(TestCase):
    """Test who can open the list of tasks for a single request"""

    def setUp(self):
        self.foia = FOIARequestFactory()
        self.url = reverse("request-task-list", kwargs={"pk": self.foia.pk})

    def test_anonymous_is_sent_to_login(self):
        response = self.client.get(self.url)
        self.assertRedirects(
            response,
            f"/accounts/login/?next={self.url}",
            fetch_redirect_response=False,
        )

    def test_request_owner_is_sent_to_login(self):
        self.client.force_login(self.foia.user)
        response = self.client.get(self.url)
        self.assertRedirects(
            response,
            f"/accounts/login/?next={self.url}",
            fetch_redirect_response=False,
        )

    def test_staff_see_the_request(self):
        self.client.force_login(UserFactory(is_staff=True))
        response = self.client.get(self.url)
        self.assertContains(response, self.foia.title)


@mock.patch("muckrock.message.notifications.SlackNotification.send", mock_send)
class TaskListViewPOSTTests(TestCase):
    """Tests POST requests to the Task list view"""

    # we have to get the task again if we want to see the updated value

    def setUp(self):
        self.url = reverse("response-task-list")
        self.view = ResponseTaskList.as_view()
        self.user = UserFactory(is_staff=True)
        self.task = ResponseTaskFactory()

    def test_post_resolve_task(self):
        data = {"resolve": "truthy", "task": self.task.pk}
        http_post_response(self.url, self.view, data, self.user)
        self.task.refresh_from_db()
        assert (
            self.task.resolved
        ), 'Tasks should be resolved by posting the task ID with a "resolve" request.'
        assert (
            self.task.resolved_by == self.user
        ), "Task should record the logged in user who resolved it."

    def test_post_do_not_resolve_task(self):
        self.client.post(self.url, {"task": self.task.pk})
        self.task.refresh_from_db()
        assert (
            not self.task.resolved
        ), 'Tasks should not be resolved when no "resolve" data is POSTed.'


@mock.patch("muckrock.message.notifications.SlackNotification.send", mock_send)
class TaskListViewBatchedPOSTTests(TestCase):
    """Tests batched POST requests for all tasks"""

    # we have to get the task again if we want to see the updated value

    def setUp(self):
        self.url = reverse("response-task-list")
        self.view = ResponseTaskList.as_view()
        self.user = UserFactory(is_staff=True)
        task1 = ResponseTaskFactory()
        task2 = ResponseTaskFactory()
        task3 = ResponseTaskFactory()
        self.tasks = [task1, task2, task3]

    def test_batch_resolve_tasks(self):
        data = {"resolve": "truthy", "tasks": [_task.id for _task in self.tasks]}
        http_post_response(self.url, self.view, data, self.user)
        for _task in self.tasks:
            _task.refresh_from_db()
            assert _task.resolved, (
                "Task %d should be resolved when doing a batched resolve" % _task.pk
            )


@mock.patch("muckrock.message.notifications.SlackNotification.send", mock_send)
class MultiRequestTaskViewTests(TestCase):
    """Tests MultiRequestTask-specific POST handlers"""

    def setUp(self):
        self.url = reverse("multirequest-task-list")
        self.view = MultiRequestTaskList.as_view()
        self.staff = UserFactory(is_staff=True)
        self.agencies = AgencyFactory.create_batch(2)

    def _task(self, **user_kwargs):
        """A multirequest task awaiting review"""
        composer = FOIAComposerFactory(
            status="submitted",
            agencies=self.agencies,
            user=UserFactory(**user_kwargs),
        )
        return MultiRequestTask.objects.create(composer=composer)

    def test_submit(self):
        """Staff may approve a multirequest for a user in good standing"""
        task = self._task()
        data = {
            "task_submit": "truthy",
            "task": task.pk,
            "agencies": [a.pk for a in self.agencies],
        }
        http_post_response(self.url, self.view, data, self.staff)
        task.refresh_from_db()
        assert task.resolved

    def test_submit_blocked_from_filing(self):
        """Staff may not approve a multirequest for a blocked user"""
        task = self._task(profile__blocked_from_filing=True)
        data = {
            "task_submit": "truthy",
            "task": task.pk,
            "agencies": [a.pk for a in self.agencies],
        }
        http_post_response(self.url, self.view, data, self.staff)
        task.refresh_from_db()
        assert not task.resolved

    def test_submit_agency_user(self):
        """Staff may not approve a multirequest made by an agency user"""
        task = self._task(profile__agency=AgencyFactory(profile=None))
        data = {
            "task_submit": "truthy",
            "task": task.pk,
            "agencies": [a.pk for a in self.agencies],
        }
        http_post_response(self.url, self.view, data, self.staff)
        task.refresh_from_db()
        assert not task.resolved


@mock.patch("muckrock.message.notifications.SlackNotification.send", mock_send)
class OrphanTaskViewTests(TestCase):
    """Tests OrphanTask-specific POST handlers"""

    def setUp(self):
        self.url = reverse("orphan-task-list")
        self.task = OrphanTaskFactory(
            communication__email__from_email__email="test@example.com",
            communication__likely_foia=FOIARequestFactory(),
        )
        user = UserFactory(username="adam", is_staff=True)
        self.client = Client()
        self.client.force_login(user)

    def test_get_single(self):
        """Should be able to view a single task"""
        response = self.client.get(reverse("orphan-task", kwargs={"pk": self.task.pk}))
        assert response.status_code == 200

    def test_get_single_404(self):
        """If the single orphan task does not exist, then 404"""
        response = self.client.get(reverse("orphan-task", kwargs={"pk": 123456789}))
        assert response.status_code == 404

    def test_move(self):
        foias = FOIARequestFactory.create_batch(2)
        foia_1_comm_count = foias[0].communications.all().count()
        foia_2_comm_count = foias[1].communications.all().count()
        starting_date = self.task.communication.datetime
        self.client.post(
            self.url,
            {
                "move": True,
                "foia_pks": ", ".join(str(f.pk) for f in foias),
                "task": self.task.pk,
            },
        )
        updated_foia_1_comm_count = foias[0].communications.all().count()
        updated_foia_2_comm_count = foias[1].communications.all().count()
        updated_task = OrphanTask.objects.get(pk=self.task.pk)
        ending_date = updated_task.communication.datetime
        assert (
            updated_task.resolved
        ), "Orphan task should be resolved by posting the FOIA pks and task ID."
        assert (
            updated_foia_1_comm_count == foia_1_comm_count + 1
        ), "Communication should be added to FOIA"
        assert (
            updated_foia_2_comm_count == foia_2_comm_count + 1
        ), "Communication should be added to FOIA"
        assert (
            starting_date == ending_date
        ), "The date of the communication should not change."

    def test_reject(self):
        self.client.post(self.url, {"reject": True, "task": self.task.pk})
        updated_task = OrphanTask.objects.get(pk=self.task.pk)
        assert updated_task.resolved, (
            "Orphan task should be rejected by posting any"
            ' truthy value to the "reject" parameter and task ID.'
        )

    def test_reject_despite_likely_foia(self):
        likely_foia = self.task.communication.likely_foia
        comm_count = likely_foia.communications.all().count()
        assert likely_foia, "Communication should have a likely FOIA for this test"
        self.client.post(
            self.url, {"move": likely_foia.pk, "reject": "true", "task": self.task.pk}
        )
        updated_comm_count = likely_foia.communications.all().count()
        assert comm_count == updated_comm_count, (
            "Rejecting an orphan with a likely FOIA should not move the "
            "communication to that FOIA"
        )

    def test_reject_and_blacklist(self):
        self.client.post(
            self.url, {"reject": "true", "blacklist": True, "task": self.task.pk}
        )
        assert BlacklistDomain.objects.filter(domain="example.com")

    @tag("slow")
    def _test_n_plus_one_query(self):
        """Should make the same number of SQL queries regardless of amount of data"""
        n_plus_one_query(self.client, self.url, OrphanTaskFactory)


@mock.patch("muckrock.message.notifications.SlackNotification.send", mock_send)
class SnailMailTaskViewTests(TestCase):
    """Tests SnailMailTask-specific POST handlers"""

    def setUp(self):
        self.url = reverse("snail-mail-task-list")
        self.task = SnailMailTaskFactory()
        user = UserFactory(username="adam", is_staff=True)
        self.client = Client()
        self.client.force_login(user)

    def test_get_single(self):
        """Should be able to view a single task"""
        response = self.client.get(
            reverse("snail-mail-task", kwargs={"pk": self.task.pk})
        )
        assert response.status_code == 200

    def test_get_single_with_file_missing_from_storage(self):
        """A file missing from storage doesn't break the task page"""
        foia_file = FOIAFileFactory(comm=self.task.communication)
        foia_file.ffile.storage.delete(foia_file.ffile.name)
        response = self.client.get(
            reverse("snail-mail-task", kwargs={"pk": self.task.pk})
        )
        assert response.status_code == 200
        assert foia_file.title in response.content.decode()

    def test_post_set_status(self):
        """Should update the status of the task's communication and associated
        request.
        """
        new_status = "ack"
        self.client.post(
            self.url, {"status": new_status, "task": self.task.pk, "save": True}
        )
        updated_task = SnailMailTask.objects.get(pk=self.task.pk)
        assert updated_task.communication.status == new_status
        assert updated_task.communication.foia.status == new_status

    def test_post_record_check(self):
        """A payment snail mail task should record the check number."""
        check_number = 42
        self.task.category = "p"
        self.task.save()
        self.client.post(
            self.url,
            {
                "status": "ack",
                "check_number": check_number,
                "task": self.task.pk,
                "save": True,
            },
        )
        self.task.refresh_from_db()
        check = Check.objects.filter(communication=self.task.communication).first()
        assert check, "A check should be generated."

    @tag("slow")
    def _test_n_plus_one_query(self):
        """Should make the same number of SQL queries regardless of amount of data"""
        n_plus_one_query(self.client, self.url, SnailMailTaskFactory)


@mock.patch("muckrock.task.models.FlaggedTask.reply")
class FlaggedTaskViewTests(TestCase):
    """Tests FlaggedTask POST handlers"""

    @mock.patch("muckrock.task.tasks.create_ticket.delay", mock.Mock())
    def setUp(self):
        password = "abc"
        self.user = UserFactory(is_staff=True, password=password)
        self.url = reverse("flagged-task-list")
        self.view = FlaggedTaskList.as_view()
        self.task = FlaggedTaskFactory()
        self.request_factory = RequestFactory()
        self.client.login(username=self.user.username, password=password)

    def test_get_single(self, mock_reply):
        """Should be able to view a single task"""
        # pylint: disable=unused-argument
        request = self.request_factory.get(
            reverse("flagged-task", kwargs={"pk": self.task.pk})
        )
        request.user = self.user
        request = mock_middleware(request)
        response = self.view(request)
        assert response.status_code == 200

    def post_request(self, data):
        """Helper to post data and get a response"""
        request = self.request_factory.post(self.url, data)
        request.user = self.user
        request = mock_middleware(request)
        response = self.view(request)
        return response

    def test_post_reply(self, mock_reply):
        """Staff should be able to reply to the user who raised the flag"""
        test_text = "Lorem ipsum"
        form = FlaggedTaskForm({"text": test_text})
        assert form.is_valid()
        post_data = form.cleaned_data
        post_data.update({"reply": "truthy", "task": self.task.pk})
        self.post_request(post_data)
        self.task.refresh_from_db()
        assert (
            not self.task.resolved
        ), "The task should not automatically resolve when replying."
        mock_reply.assert_called_with(test_text)

    def test_post_reply_resolve(self, mock_reply):
        """The task should optionally resolve when replying"""
        test_text = "Lorem ipsum"
        form = FlaggedTaskForm({"text": test_text})
        assert form.is_valid()
        post_data = form.cleaned_data
        post_data.update({"reply": "truthy", "resolve": True, "task": self.task.pk})
        self.post_request(post_data)
        self.task.refresh_from_db()
        assert self.task.resolved, "The task should resolve."
        mock_reply.assert_called_with(test_text)

    @tag("slow")
    def _test_n_plus_one_query(self, mock_reply):
        """Should make the same number of SQL queries regardless of amount of data"""
        # pylint: disable=unused-argument
        n_plus_one_query(self.client, self.url, FlaggedTaskFactory)


@mock.patch("muckrock.task.models.ProjectReviewTask.reply")
class ProjectReviewTaskViewTests(TestCase):
    """Tests FlaggedTask POST handlers"""

    def setUp(self):
        password = "abc"
        self.user = UserFactory(is_staff=True, password=password)
        self.url = reverse("projectreview-task-list")
        self.view = ProjectReviewTaskList.as_view()
        self.task = ProjectReviewTaskFactory()
        self.request_factory = RequestFactory()
        self.client.login(username=self.user.username, password=password)

    def test_get_single(self, mock_reply):
        """Should be able to view a single task"""
        # pylint: disable=unused-argument
        _url = reverse("projectreview-task", kwargs={"pk": self.task.pk})
        request = self.request_factory.get(_url)
        request.user = self.user
        request = mock_middleware(request)
        response = self.view(request)
        assert response.status_code == 200

    def post_request(self, data):
        """Helper to post data and get a response"""
        request = self.request_factory.post(self.url, data)
        request.user = self.user
        request = mock_middleware(request)
        response = self.view(request)
        return response

    def test_post_reply(self, mock_reply):
        """Staff should be able to reply to the user who raised the flag"""
        test_text = "Lorem ipsum"
        form = ProjectReviewTaskForm({"reply": test_text})
        assert form.is_valid()
        post_data = form.cleaned_data
        post_data.update({"action": "reply", "task": self.task.pk})
        self.post_request(post_data)
        self.task.refresh_from_db()
        assert (
            not self.task.resolved
        ), "The task should not automatically resolve when replying."
        mock_reply.assert_called_with(test_text)

    def test_post_reply_approve(self, mock_reply):
        """The task should optionally resolve when replying"""
        test_text = "Lorem ipsum"
        form = ProjectReviewTaskForm({"reply": test_text})
        assert form.is_valid()
        post_data = form.cleaned_data
        post_data.update({"action": "approve", "task": self.task.pk})
        self.post_request(post_data)
        self.task.refresh_from_db()
        self.task.project.refresh_from_db()
        assert self.task.project.approved, "The project should be approved."
        assert self.task.resolved, "The task should be resolved."
        mock_reply.assert_called_with(test_text, "approved")

    def test_post_reply_reject(self, mock_reply):
        """The task should optionally resolve when replying"""
        test_text = "Lorem ipsum"
        form = ProjectReviewTaskForm({"reply": test_text})
        assert form.is_valid()
        post_data = form.cleaned_data
        post_data.update({"action": "reject", "task": self.task.pk})
        self.post_request(post_data)
        self.task.refresh_from_db()
        self.task.project.refresh_from_db()
        assert self.task.project.private, "The project should be made private."
        assert self.task.resolved, "The task should be resolved."
        mock_reply.assert_called_with(test_text, "rejected")

    @tag("slow")
    def _test_n_plus_one_query(self, mock_reply):
        """Should make the same number of SQL queries regardless of amount of data"""
        # pylint: disable=unused-argument
        n_plus_one_query(self.client, self.url, ProjectReviewTaskFactory)


@mock.patch("muckrock.message.notifications.SlackNotification.send", mock_send)
class NewAgencyTaskViewTests(TestCase):
    """Tests NewAgencyTask-specific POST handlers"""

    def setUp(self):
        self.url = reverse("new-agency-task-list")
        self.task = NewAgencyTaskFactory(agency__status="pending")
        user = UserFactory(username="adam", is_staff=True)
        self.client = Client()
        self.client.force_login(user)

    def test_get_single(self):
        """Should be able to view a single task"""
        response = self.client.get(
            reverse("new-agency-task", kwargs={"pk": self.task.pk})
        )
        assert response.status_code == 200

    def test_post_accept(self):
        contact_data = {
            f"{self.task.pk}-name": "Test Agency",
            f"{self.task.pk}-address_street": "1234 Whatever Street",
            f"{self.task.pk}-email": "who.cares@whatever.com",
            f"{self.task.pk}-portal_type": "other",
            f"{self.task.pk}-phone": "",
            f"{self.task.pk}-fax": "",
            f"{self.task.pk}-jurisdiction": self.task.agency.jurisdiction.pk,
        }
        form = AgencyForm(
            contact_data, instance=self.task.agency, prefix=str(self.task.pk)
        )
        assert form.is_valid()
        contact_data.update({"approve": True, "task": self.task.pk})
        self.client.post(self.url, contact_data)
        updated_task = NewAgencyTask.objects.get(pk=self.task.pk)
        assert updated_task.agency.status == "approved"
        assert updated_task.resolved

    def test_post_replace(self):
        """Rejecting the agency with a replacement agency"""
        replacement = AgencyFactory()
        self.client.post(
            self.url,
            {
                "replace": True,
                "task": self.task.pk,
                f"{self.task.pk}-replace_agency": replacement.pk,
                f"{self.task.pk}-replace_jurisdiction": replacement.jurisdiction.pk,
            },
        )
        updated_task = NewAgencyTask.objects.get(pk=self.task.pk)
        assert updated_task.agency.status == "rejected"
        assert updated_task.resolved

    @tag("slow")
    def _test_n_plus_one_query(self):
        """Should make the same number of SQL queries regardless of amount of data"""
        n_plus_one_query(self.client, self.url, NewAgencyTaskFactory)


@mock.patch("muckrock.message.notifications.SlackNotification.send", mock_send)
class ResponseTaskListViewTests(TestCase):
    """Tests ResponseTask-specific POST handlers"""

    def setUp(self):
        password = "abc"
        self.user = UserFactory(is_staff=True, password=password)
        self.url = reverse("response-task-list")
        self.view = ResponseTaskList.as_view()
        self.task = ResponseTaskFactory()
        self.client.login(username=self.user.username, password=password)

    def test_get_list(self):
        """Staff users should be able to view a list of tasks."""
        response = http_get_response(self.url, self.view, self.user)
        assert response.status_code == 200

    @tag("slow")
    def _test_n_plus_one_query(self):
        """Should make the same number of SQL queries regardless of amount of data"""
        n_plus_one_query(self.client, self.url, ResponseTaskFactory)

    def test_get_single(self):
        """Staff users should be able to view a single task"""
        url = reverse("response-task", kwargs={"pk": self.task.pk})
        response = http_get_response(url, self.view, self.user)
        assert response.status_code == 200

    def test_post_set_price(self):
        """Setting the price should update the price on the response's request."""
        price = 1
        foia = self.task.communication.foia
        logging.info(foia.agency)
        data = {"status": "done", "price": price, "task": self.task.pk, "save": True}
        http_post_response(self.url, self.view, data, self.user)
        self.task.refresh_from_db()
        foia.refresh_from_db()
        assert foia.price == float(price), "The price on the FOIA should be set."
        assert self.task.resolved, "Setting the price should resolve the task."

    def test_post_set_status(self):
        """Setting the status should save it to the response and request, then
        resolve task.
        """
        status_change = "done"
        data = {
            "status": status_change,
            "set_foia": True,
            "task": self.task.pk,
            "save": True,
        }
        http_post_response(self.url, self.view, data, self.user)
        self.task.refresh_from_db()
        self.task.communication.refresh_from_db()
        self.task.communication.foia.refresh_from_db()
        comm_status = self.task.communication.status
        foia_status = self.task.communication.foia.status
        assert (
            comm_status == status_change
        ), "The status change should be saved to the communication."
        assert foia_status == status_change, "The status of the FOIA should be set."
        assert self.task.resolved, "Setting the status should resolve the task"

    def test_post_set_code(self):
        """Setting the scan code should save it to the response and request, then
        resolve task, and unhide to communication.
        """
        task = ResponseTaskFactory(scan=True, communication__hidden=True)
        code = "RES"
        data = {"code": code, "set_foia": True, "task": task.pk, "save": True}
        http_post_response(self.url, self.view, data, self.user)
        task.refresh_from_db()
        task.communication.refresh_from_db()
        task.communication.foia.refresh_from_db()
        assert task.communication.communication == CODES[code][2]
        assert task.communication.status == CODES[code][1]
        assert task.communication.foia.status == CODES[code][1]
        assert task.resolved
        assert not task.communication.hidden

    def test_post_set_comm_status(self):
        """Setting the status on just the communication should not influence
        its request."""
        status_change = "done"
        existing_foia_status = self.task.communication.foia.status
        data = {
            "status": status_change,
            "set_foia": False,
            "task": self.task.pk,
            "save": True,
        }
        http_post_response(self.url, self.view, data, self.user)
        self.task.refresh_from_db()
        self.task.communication.refresh_from_db()
        self.task.communication.foia.refresh_from_db()
        comm_status = self.task.communication.status
        foia_status = self.task.communication.foia.status
        assert (
            comm_status == status_change
        ), "The status change should be saved to the communication."
        assert (
            foia_status == existing_foia_status
        ), "The status of the FOIA should not be changed."
        assert self.task.resolved, "Settings the status should resolve the task."

    def test_post_tracking_number(self):
        """Setting the tracking number should save it to the response's request."""
        new_tracking_id = "ABC123OMGWTF"
        data = {
            "tracking_number": new_tracking_id,
            "status": "done",
            "task": self.task.pk,
            "save": True,
        }
        http_post_response(self.url, self.view, data, self.user)
        self.task.refresh_from_db()
        self.task.communication.refresh_from_db()
        self.task.communication.foia.refresh_from_db()
        foia_tracking = self.task.communication.foia.current_tracking_id()
        assert (
            foia_tracking == new_tracking_id
        ), "The new tracking number should be saved to the associated request."
        assert self.task.resolved, "Setting the tracking number should resolve the task"

    def test_post_move(self):
        """Moving the response should save it to a new request."""
        other_foia = FOIARequestFactory()
        starting_date = self.task.communication.datetime
        data = {
            "move": other_foia.id,
            "status": "done",
            "task": self.task.pk,
            "save": True,
        }
        http_post_response(self.url, self.view, data, self.user)
        self.task.refresh_from_db()
        self.task.communication.refresh_from_db()
        ending_date = self.task.communication.datetime
        assert (
            self.task.communication.foia == other_foia
        ), "The response should be moved to a different FOIA."
        assert self.task.resolved, "Moving the status should resolve the task"
        assert (
            starting_date == ending_date
        ), "Moving the communication should not change its date."

    def test_post_move_multiple(self):
        """Moving the response to multiple requests modify all the requests."""
        other_foias = [FOIARequestFactory(), FOIARequestFactory(), FOIARequestFactory()]
        move_to_ids = ", ".join([str(foia.id) for foia in other_foias])
        change_status = "done"
        change_tracking = "DEADBEEF"
        data = {
            "move": move_to_ids,
            "status": change_status,
            "tracking_number": change_tracking,
            "task": self.task.pk,
            "save": True,
        }
        http_post_response(self.url, self.view, data, self.user)
        for foia in other_foias:
            foia.refresh_from_db()
            assert (
                change_tracking == foia.current_tracking_id()
            ), "Tracking should update for each request in move list."

    def test_terrible_data(self):
        """Posting awful data shouldn't cause everything to collapse."""
        data = {
            "move": "omglol, howru",
            "status": "notastatus",
            "tracking_number": ["wtf"],
            "task": self.task.pk,
        }
        response = http_post_response(self.url, self.view, data, self.user)
        assert response

    def test_foia_integrity(self):
        """
        Updating a request through a task should maintain integrity of that
        request's data.
        This is in response to issue #387.
        """
        # first saving a comm
        foia = self.task.communication.foia
        num_comms = foia.communications.count()
        foia.create_out_communication(
            from_user=foia.user, text="Just testing", user=foia.user
        )
        assert (
            foia.communications.count() == num_comms + 1
        ), "Should add a new communication to the FOIA."
        num_comms = foia.communications.count()
        # next try resolving the task with a tracking number set
        data = {"resolve": "true", "tracking_number": "12345", "task": self.task.pk}
        http_post_response(self.url, self.view, data, self.user)
        foia.refresh_from_db()
        assert (
            foia.communications.count() == num_comms
        ), "The number of communications should not have changed from before."


class NewPortalTaskListViewTests(TestCase):
    """Tests NewPortalTask-specific view tests"""

    def setUp(self):
        password = "abc"
        self.user = UserFactory(is_staff=True, password=password)
        self.url = reverse("new-portal-task-list")
        self.view = NewPortalTaskList.as_view()
        self.task = NewPortalTaskFactory()
        self.client.login(username=self.user.username, password=password)

    def test_get_list(self):
        """Staff users should be able to view a list of tasks."""
        response = http_get_response(self.url, self.view, self.user)
        assert response.status_code == 200

    @tag("slow")
    def _test_n_plus_one_query(self):
        """Should make the same number of SQL queries regardless of amount of data"""
        n_plus_one_query(self.client, self.url, NewPortalTaskFactory)


class ReviewAgencyTaskListViewTests(TestCase):
    """Tests ReviewAgencyTask-specific view tests"""

    def setUp(self):
        password = "abc"
        self.user = UserFactory(is_staff=True, password=password)
        self.url = reverse("review-agency-task-list")
        self.view = ReviewAgencyTaskList.as_view()
        self.task = ReviewAgencyTaskFactory()
        self.client.login(username=self.user.username, password=password)

    def test_get_list(self):
        """Staff users should be able to view a list of tasks."""
        response = http_get_response(self.url, self.view, self.user)
        assert response.status_code == 200

    def task_html(self):
        """One task as rendered in the queue"""
        url = reverse("review-agency-task", kwargs={"pk": self.task.pk})
        return self.client.get(url).content.decode()

    def test_task_links_to_repair_and_keeps_inline_form(self):
        """The agency repair page is linked; the inline form stays for now"""
        content = self.task_html()
        assert (
            reverse("review-agency-detail", kwargs={"pk": self.task.agency_id})
            in content
        )
        assert "review-agency-placeholder" in content
        assert "email_or_fax" in content
        assert 'name="update"' in content
        assert 'name="zendesk"' in content
        assert 'name="resolve"' in content

    def test_ajax_panel_loads(self):
        """The inline panel's endpoint still renders"""
        response = self.client.get(
            reverse("review-agency-ajax", kwargs={"pk": self.task.pk})
        )
        assert response.status_code == 200

    @mock.patch("muckrock.task.models.ReviewAgencyTask.update_contact")
    def test_update_post_repairs(self, mock_update_contact):
        """The inline form still updates contact info"""
        self.client.post(
            self.url,
            {
                "update": "true",
                "task": self.task.pk,
                "%d-email_or_fax" % self.task.pk: "new@example.gov",
            },
        )
        mock_update_contact.assert_called_once()

    def test_resolve_still_works(self):
        """Resolve is still available from the queue"""
        self.client.post(self.url, {"resolve": "true", "task": self.task.pk})
        self.task.refresh_from_db()
        assert self.task.resolved


class PortalTaskListViewTests(TestCase):
    """Tests PortalTask-specific view tests"""

    def setUp(self):
        password = "abc"
        self.user = UserFactory(is_staff=True, password=password)
        self.url = reverse("portal-task-list")
        self.view = PortalTaskList.as_view()
        self.task = PortalTaskFactory()
        self.client.login(username=self.user.username, password=password)

    def test_get_list(self):
        """Staff users should be able to view a list of tasks."""
        response = http_get_response(self.url, self.view, self.user)
        assert response.status_code == 200
