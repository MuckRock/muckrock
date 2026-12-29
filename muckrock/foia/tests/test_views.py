"""
Tests for the FOIA views
"""

# pylint: disable=too-many-lines

# Django
from django.contrib.auth.models import AnonymousUser, User
from django.db import connection
from django.http.request import QueryDict
from django.http.response import Http404
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse
from django.utils import timezone

# Standard Library
import datetime
from datetime import date, timedelta
from operator import attrgetter
from unittest import mock

# Third Party
import pytest
import requests_mock
from actstream.actions import follow, is_following, unfollow

# MuckRock
from muckrock.core.factories import (
    AgencyFactory,
    AppealAgencyFactory,
    OrganizationUserFactory,
    ProfessionalUserFactory,
    ProjectFactory,
    UserFactory,
)
from muckrock.core.helpers import get_404, get_allowed
from muckrock.core.test_utils import http_post_response, mock_middleware, mock_squarelet
from muckrock.crowdfund.models import Crowdfund
from muckrock.foia.factories import (
    FOIACommunicationFactory,
    FOIAComposerFactory,
    FOIARequestFactory,
    FOIATemplateFactory,
)
from muckrock.foia.forms import FOIAOwnerForm
from muckrock.foia.models import FOIAComposer, FOIARequest
from muckrock.foia.views import (
    ComposerDetail,
    CreateComposer,
    Detail,
    FollowingRequestList,
    MyRequestList,
    RequestList,
    SharedRequestList,
    UpdateComposer,
    autosave,
    crowdfund_request,
    raw,
)
from muckrock.jurisdiction.factories import ExampleAppealFactory
from muckrock.jurisdiction.models import Appeal
from muckrock.project.forms import ProjectManagerForm
from muckrock.task.factories import (
    NewAgencyTaskFactory,
    PortalTaskFactory,
    ResponseTaskFactory,
    SnailMailTaskFactory,
)
from muckrock.task.models import PortalTask, SnailMailTask


class TestFOIAViews(TestCase):
    """Functional tests for FOIA"""

    def setUp(self):
        """Set up tests"""
        UserFactory(username="MuckrockStaff")

    # views
    def test_foia_list(self):
        """Test the foia-list view"""

        response = get_allowed(self.client, reverse("foia-list"))
        assert set(response.context["object_list"]) == set(
            FOIARequest.objects.get_viewable(AnonymousUser()).order_by(
                "-composer__datetime_submitted"
            )[:12]
        )

    def test_foia_list_user(self):
        """Test the foia-list-user view"""

        users = UserFactory.create_batch(2)
        FOIARequestFactory.create_batch(4, composer__user=users[0])
        FOIARequestFactory.create_batch(3, composer__user=users[1])

        for user in users:
            response = get_allowed(
                self.client, reverse("foia-list-user", kwargs={"user_pk": user.pk})
            )
            assert set(response.context["object_list"]) == set(
                FOIARequest.objects.get_viewable(AnonymousUser()).filter(
                    composer__user=user
                )
            )
            assert all(foia.user == user for foia in response.context["object_list"])

    def test_foia_sorted_list(self):
        """Test sorting on foia-list view"""

        for field in ["title", "date_submitted"]:
            for order in ["asc", "desc"]:
                response = get_allowed(
                    self.client,
                    reverse("foia-list") + "?sort=%s&order=%s" % (field, order),
                )
                assert [f.title for f in response.context["object_list"]] == [
                    f.title
                    for f in sorted(
                        response.context["object_list"],
                        key=attrgetter(field),
                        reverse=(order == "desc"),
                    )
                ]

    def test_foia_bad_sort(self):
        """Test sorting against a non-existant field"""
        response = get_allowed(self.client, reverse("foia-list") + "?sort=test")
        assert response.status_code == 200

    def test_foia_detail(self):
        """Test the foia-detail view"""

        foia = FOIARequestFactory()
        get_allowed(
            self.client,
            reverse(
                "foia-detail",
                kwargs={
                    "idx": foia.pk,
                    "slug": foia.slug,
                    "jurisdiction": foia.jurisdiction.slug,
                    "jidx": foia.jurisdiction.pk,
                },
            ),
        )

    def test_foia_detail_print(self):
        """The print view should render with metadata and communications"""

        foia = FOIARequestFactory()
        FOIACommunicationFactory(foia=foia)
        response = get_allowed(
            self.client,
            reverse(
                "foia-detail-print",
                kwargs={
                    "idx": foia.pk,
                    "slug": foia.slug,
                    "jurisdiction": foia.jurisdiction.slug,
                    "jidx": foia.jurisdiction.pk,
                },
            ),
        )
        assert b"request-print" in response.content

    def test_feeds(self):
        """Test the RSS feed views"""

        user = UserFactory()
        foias = FOIARequestFactory.create_batch(4, composer__user=user)

        get_allowed(self.client, reverse("foia-submitted-feed"))
        get_allowed(self.client, reverse("foia-done-feed"))
        get_allowed(self.client, reverse("foia-feed", kwargs={"idx": foias[0].pk}))
        get_allowed(
            self.client,
            reverse("foia-user-submitted-feed", kwargs={"username": user.username}),
        )
        get_allowed(
            self.client,
            reverse("foia-user-done-feed", kwargs={"username": user.username}),
        )
        get_allowed(
            self.client, reverse("foia-user-feed", kwargs={"username": user.username})
        )

    def test_404_views(self):
        """Test views that should give a 404 error"""

        get_404(
            self.client,
            reverse(
                "foia-detail",
                kwargs={
                    "idx": 1,
                    "slug": "test-c",
                    "jurisdiction": "massachusetts",
                    "jidx": 1,
                },
            ),
        )
        get_404(
            self.client,
            reverse(
                "foia-detail",
                kwargs={
                    "idx": 2,
                    "slug": "test-c",
                    "jurisdiction": "massachusetts",
                    "jidx": 1,
                },
            ),
        )


class TestProcessingRequestList(TestCase):
    """Tests for the staff processing request lists"""

    def test_foia_processing_list(self):
        """Test the foia processing list view"""

        user = UserFactory(username="adam", is_staff=True)
        self.client.force_login(user)
        get_allowed(self.client, reverse("foia-list-processing"))

    def test_foia_processing_list_scrolls(self):
        """The processing table sits in a box that scrolls when it is too wide"""

        self.client.force_login(UserFactory(is_staff=True))
        FOIARequestFactory(status="submitted")
        response = get_allowed(self.client, reverse("foia-list-processing"))
        content = response.content.decode()
        wrapper = content.index('<div class="processing-table">')
        assert (
            wrapper
            < content.index("<table", wrapper)
            < content.index("</div>", wrapper)
        )

    def test_foia_processing_list_days(self):
        """Processing days only show for submitted requests, task age always shows"""

        user = UserFactory(is_staff=True)
        self.client.force_login(user)
        stale = FOIARequestFactory(
            status="ack", date_processing=date.today() - timedelta(days=17)
        )
        task = PortalTaskFactory(communication__foia=stale)
        PortalTask.objects.filter(pk=task.pk).update(
            date_created=timezone.now() - timedelta(days=3)
        )
        submitted = FOIARequestFactory(
            status="submitted", date_processing=date.today() - timedelta(days=11)
        )
        PortalTaskFactory(communication__foia=submitted)

        response = get_allowed(self.client, reverse("foia-list-processing-portal"))
        content = response.content.decode()
        assert "17 days" not in content
        assert "3 days" in content
        assert "11 days" in content

    def test_foia_processing_list_sort_task_age(self):
        """Processing requests can be sorted by the age of their open task"""

        user = UserFactory(is_staff=True)
        self.client.force_login(user)
        no_task = FOIARequestFactory(status="submitted")
        newer = FOIARequestFactory(status="submitted")
        newer_task = PortalTaskFactory(communication__foia=newer)
        older = FOIARequestFactory(status="submitted")
        older_task = SnailMailTaskFactory(communication__foia=older)
        PortalTask.objects.filter(pk=newer_task.pk).update(
            date_created=timezone.now() - timedelta(days=5)
        )
        SnailMailTask.objects.filter(pk=older_task.pk).update(
            date_created=timezone.now() - timedelta(days=9)
        )

        url = reverse("foia-list-processing")
        response = get_allowed(self.client, url + "?sort=task_age&order=desc")
        assert list(response.context["object_list"]) == [older, newer, no_task]
        response = get_allowed(self.client, url + "?sort=task_age&order=asc")
        assert list(response.context["object_list"]) == [no_task, newer, older]

    def test_foia_processing_list_shows_highest_priority_task(self):
        """A request with several open tasks shows the highest priority one"""

        self.client.force_login(UserFactory(is_staff=True))
        foia = FOIARequestFactory(status="submitted")
        snail_mail = SnailMailTaskFactory(communication__foia=foia)
        NewAgencyTaskFactory(agency=foia.agency)

        response = get_allowed(self.client, reverse("foia-list-processing"))
        (row,) = response.context["object_list"]
        assert row.processing_task == snail_mail
        content = response.content.decode()
        assert "Snail Mail" in content
        assert 'value="NewAgencyTask"' not in content
        assert f'name="zendesk_pk" value="{snail_mail.pk}"' in content
        assert 'name="zendesk_name" value="SnailMailTask"' in content

    def test_foia_processing_list_user(self):
        """Processing requests show their user, and users can be filtered out"""

        self.client.force_login(UserFactory(is_staff=True))
        kept = FOIARequestFactory(
            status="submitted", composer__user__profile__full_name="Kept Person"
        )
        dropped = FOIARequestFactory(
            status="submitted", composer__user__profile__full_name="Dropped Person"
        )

        url = reverse("foia-list-processing")
        response = get_allowed(self.client, url)
        content = response.content.decode()
        assert "Kept Person" in content
        assert "Dropped Person" in content
        response = get_allowed(self.client, f"{url}?exclude_user={dropped.user.pk}")
        assert list(response.context["object_list"]) == [kept]

    def test_foia_processing_list_queries(self):
        """The processing list's query count does not grow with its rows"""

        self.client.force_login(UserFactory(is_staff=True))
        url = reverse("foia-list-processing")
        PortalTaskFactory(
            communication__foia__status="submitted", assigned=UserFactory()
        )
        # The first request seeds site settings, which would skew the count
        get_allowed(self.client, url)
        with CaptureQueriesContext(connection) as one_row:
            get_allowed(self.client, url)
        for _ in range(3):
            PortalTaskFactory(
                communication__foia__status="submitted", assigned=UserFactory()
            )
        with CaptureQueriesContext(connection) as four_rows:
            get_allowed(self.client, url)
        assert len(four_rows) == len(one_row)

    def test_foia_processing_list_assignee(self):
        """Processing requests show who their open task is assigned to"""

        self.client.force_login(UserFactory(is_staff=True))
        PortalTaskFactory(
            communication__foia__status="submitted",
            assigned=UserFactory(profile__full_name="Assigned Staffer"),
        )
        response = get_allowed(self.client, reverse("foia-list-processing"))
        assert "Assigned Staffer" in response.content.decode()

    def test_foia_processing_list_edit_note(self):
        """Staff can edit an open task's note from the portal processing list"""

        self.client.force_login(UserFactory(is_staff=True))
        task = PortalTaskFactory(communication__foia__status="submitted")
        url = reverse("foia-list-processing-portal")

        response = self.client.post(
            url,
            {"note_pk": task.pk, "note_name": "PortalTask", "note": "Call on Monday"},
        )
        assert response.status_code == 302
        task.refresh_from_db()
        assert task.note == "Call on Monday"
        response = get_allowed(self.client, url)
        assert "Call on Monday" in response.content.decode()

    def test_foia_processing_list_edit_note_other_task(self):
        """Notes can only be edited on the task types the processing list shows"""

        self.client.force_login(UserFactory(is_staff=True))
        task = ResponseTaskFactory()
        self.client.post(
            reverse("foia-list-processing"),
            {"note_pk": task.pk, "note_name": "ResponseTask", "note": "Changed"},
        )
        task.refresh_from_db()
        assert task.note == ""

    def test_foia_processing_list_zendesk_portal(self):
        """The portal processing list creates ZenDesk tickets"""

        self.client.force_login(UserFactory(is_staff=True))
        task = PortalTaskFactory(communication__foia__status="submitted")
        with mock.patch("muckrock.foia.views.list.create_generic_ticket") as create:
            self.client.post(
                reverse("foia-list-processing-portal"),
                {
                    "zendesk_pk": task.pk,
                    "zendesk_name": "PortalTask",
                    "zendesk_note": "Help",
                },
            )
        create.delay.assert_called_once()

    def test_foia_processing_list_filter_assignee(self):
        """Processing requests can be filtered to, or away from, an assignee"""

        self.client.force_login(UserFactory(is_staff=True))
        staffer = UserFactory()
        theirs = PortalTaskFactory(
            communication__foia__status="submitted", assigned=staffer
        ).communication.foia
        others = SnailMailTaskFactory(
            communication__foia__status="submitted", assigned=UserFactory()
        ).communication.foia
        unassigned = FOIARequestFactory(status="submitted")

        url = reverse("foia-list-processing")
        response = get_allowed(self.client, f"{url}?assignee={staffer.pk}")
        assert list(response.context["object_list"]) == [theirs]
        response = get_allowed(self.client, f"{url}?exclude_assignee={staffer.pk}")
        assert set(response.context["object_list"]) == {others, unassigned}

    def test_foia_processing_list_filter_task_type(self):
        """Processing requests can be filtered by the type of their open task"""

        self.client.force_login(UserFactory(is_staff=True))
        PortalTaskFactory(communication__foia__status="submitted")
        new_agency = FOIARequestFactory(status="submitted")
        NewAgencyTaskFactory(agency=new_agency.agency)

        url = reverse("foia-list-processing")
        response = get_allowed(self.client, f"{url}?task_type=new_agency")
        assert list(response.context["object_list"]) == [new_agency]


class TestRequestDetailView(TestCase):
    """Request detail views support a wide variety of interactions"""

    def setUp(self):
        agency = AgencyFactory(appeal_agency=AppealAgencyFactory())
        self.foia = FOIARequestFactory(agency=agency)
        self.view = Detail.as_view()
        self.url = self.foia.get_absolute_url()
        self.kwargs = {
            "jurisdiction": self.foia.jurisdiction.slug,
            "jidx": self.foia.jurisdiction.id,
            "slug": self.foia.slug,
            "idx": self.foia.id,
        }
        UserFactory(username="MuckrockStaff")

    def test_add_tags(self):
        """Posting a collection of tags to a request should update its tags."""
        data = {"action": "tags", "tags": ["foo", "bar"]}
        http_post_response(self.url, self.view, data, self.foia.user, **self.kwargs)
        self.foia.refresh_from_db()
        assert "foo" in [tag.name for tag in self.foia.tags.all()]
        assert "bar" in [tag.name for tag in self.foia.tags.all()]

    def test_add_projects(self):
        """Posting a collection of projects to a request should add it to those
        projects."""
        project = ProjectFactory()
        project.contributors.add(self.foia.user)
        form = ProjectManagerForm({"projects": [project.pk]}, user=self.foia.user)
        assert form.is_valid()
        data = {"action": "projects"}
        data.update(form.data)
        http_post_response(self.url, self.view, data, self.foia.user, **self.kwargs)
        project.refresh_from_db()
        assert self.foia in project.requests.all()

    def test_appeal(self):
        """Appealing a request should send a new communication,
        record the details of the appeal, and update the status of the request."""
        comm_count = self.foia.communications.count()
        data = {"action": "appeal", "text": "Lorem ipsum"}
        http_post_response(self.url, self.view, data, self.foia.user, **self.kwargs)
        self.foia.refresh_from_db()
        assert self.foia.status == "appealing"
        assert self.foia.communications.count() == comm_count + 1
        assert (
            self.foia.communications.last().communication == data["text"]
        ), "The appeal should use the language provided by the user."
        appeal = Appeal.objects.last()
        assert appeal, "An Appeal object should be created."
        assert (
            self.foia.communications.last() == appeal.communication
        ), "The appeal should reference the communication that was created."

    def test_appeal_example(self):
        """If an example appeal is used to base the appeal off of,
        then the examples should be recorded to the appeal object as well."""
        example_appeal = ExampleAppealFactory()
        data = {
            "action": "appeal",
            "text": "Lorem ipsum",
            "base_language": example_appeal.pk,
        }
        http_post_response(self.url, self.view, data, self.foia.user, **self.kwargs)
        self.foia.refresh_from_db()
        appeal = Appeal.objects.last()
        assert appeal.base_language, "The appeal should record its base language."
        assert appeal.base_language.count(), 1

    def test_unauthorized_appeal(self):
        """Appealing a request without permission should not do anything."""
        unauth_user = UserFactory()
        comm_count = self.foia.communications.count()
        previous_status = self.foia.status
        data = {"action": "appeal", "text": "Lorem ipsum"}
        http_post_response(self.url, self.view, data, unauth_user, **self.kwargs)
        self.foia.refresh_from_db()
        assert (
            self.foia.status == previous_status
        ), "The status of the request should not be changed."
        assert (
            self.foia.communications.count() == comm_count
        ), "No communication should be added to the request."

    def test_missing_appeal(self):
        """An appeal that is missing its language should not do anything."""
        comm_count = self.foia.communications.count()
        previous_status = self.foia.status
        data = {"action": "appeal", "text": ""}
        http_post_response(self.url, self.view, data, self.foia.user, **self.kwargs)
        self.foia.refresh_from_db()
        assert (
            self.foia.status == previous_status
        ), "The status of the request should not be changed."
        assert (
            self.foia.communications.count() == comm_count
        ), "No communication should be added to the request."

    def test_unappealable_request(self):
        """An appeal on a request that cannot be appealed should not do anything."""
        self.foia.status = "submitted"
        self.foia.save()
        assert not self.foia.has_perm(self.foia.user, "appeal")
        comm_count = self.foia.communications.count()
        previous_status = self.foia.status
        data = {"action": "appeal", "text": "Lorem ipsum"}
        http_post_response(self.url, self.view, data, self.foia.user, **self.kwargs)
        self.foia.refresh_from_db()
        assert (
            self.foia.status == previous_status
        ), "The status of the request should not be changed."
        assert (
            self.foia.communications.count() == comm_count
        ), "No communication should be added to the request."

    def test_post_status(self):
        """A user updating the status of their request should update the status,
        open a status change task, and close any open response tasks"""
        assert self.foia.status != "done"
        communication = FOIACommunicationFactory(foia=self.foia)
        response_task = ResponseTaskFactory(communication=communication, resolved=False)
        data = {"action": "status", "status": "done"}
        http_post_response(self.url, self.view, data, self.foia.user, **self.kwargs)
        self.foia.refresh_from_db()
        assert self.foia.status == "done"
        response_task.refresh_from_db()
        assert response_task.resolved


class TestFollowingRequestList(TestCase):
    """Test to make sure following request list shows correct requests"""

    def test_following_request_list(self):
        """Test to make sure following request list shows correct requests"""
        user = UserFactory()
        factory = RequestFactory()
        request = factory.get(reverse("foia-list-following"))
        request.user = user
        foias = FOIARequestFactory.create_batch(7)
        for foia in foias[::2]:
            follow(user, foia)
        response = FollowingRequestList.as_view()(request)
        assert len(response.context_data["object_list"]) == 4
        for foia in foias[::2]:
            assert foia in response.context_data["object_list"]

        unfollow(user, foias[2])
        response = FollowingRequestList.as_view()(request)
        assert len(response.context_data["object_list"]) == 3
        for foia in (foias[0], foias[4], foias[6]):
            assert foia in response.context_data["object_list"]


class TestSharedRequestList(TestCase):
    """The shared-with-you list shows requests where the user is a collaborator."""

    def setUp(self):
        self.factory = RequestFactory()
        self.user = UserFactory()
        UserFactory(username="MuckrockStaff")

    def _get_list(self, user):
        request = self.factory.get(reverse("foia-list-shared"))
        request.user = user
        request = mock_middleware(request)
        return SharedRequestList.as_view()(request)

    def test_shows_edit_collaborations(self):
        """Requests where the user is an editor should appear."""
        foia = FOIARequestFactory()
        foia.add_editor(self.user)
        response = self._get_list(self.user)
        assert foia in response.context_data["object_list"]

    def test_shows_view_collaborations(self):
        """Requests where the user is a viewer should appear."""
        foia = FOIARequestFactory()
        foia.add_viewer(self.user)
        response = self._get_list(self.user)
        assert foia in response.context_data["object_list"]

    def test_excludes_owned_requests(self):
        """Requests the user owns (but isn't a collaborator on) should NOT appear —
        those belong under 'Yours', not 'Shared With You'."""
        owned = FOIARequestFactory(composer__user=self.user)
        response = self._get_list(self.user)
        assert owned not in response.context_data["object_list"]

    def test_excludes_unrelated_requests(self):
        """Requests the user has no relationship to should not appear."""
        other = FOIARequestFactory()
        response = self._get_list(self.user)
        assert other not in response.context_data["object_list"]

    def test_excludes_others_collaborations(self):
        """A request shared with someone else should not appear for this user."""
        someone_else = UserFactory()
        foia = FOIARequestFactory()
        foia.add_editor(someone_else)
        response = self._get_list(self.user)
        assert foia not in response.context_data["object_list"]

    def test_no_duplicate_rows(self):
        """A request should appear once even if the join could fan out."""
        foia = FOIARequestFactory()
        foia.add_editor(self.user)
        response = self._get_list(self.user)
        object_list = list(response.context_data["object_list"])
        assert object_list.count(foia) == 1


class TestBulkActions(TestCase):
    """Test the bulk actions on the list views"""

    # pylint: disable=protected-access

    def test_follow(self):
        """Test bulk following"""
        public_foia = FOIARequestFactory()
        private_foia = FOIARequestFactory(embargo_status="embargo")
        user = UserFactory()

        RequestList()._follow(
            FOIARequest.objects.filter(pk__in=[public_foia.pk, private_foia.pk]),
            user,
            {},
        )

        assert is_following(user, public_foia)
        assert not is_following(user, private_foia)

    def test_unfollow(self):
        """Test bulk unfollowing"""
        follow_foia = FOIARequestFactory()
        unfollow_foia = FOIARequestFactory()
        user = UserFactory()

        follow(user, follow_foia, actor_only=False)

        RequestList()._unfollow(
            FOIARequest.objects.filter(pk__in=[follow_foia.pk, unfollow_foia.pk]),
            user,
            {},
        )

        assert not is_following(user, follow_foia)
        assert not is_following(user, unfollow_foia)

    def test_extend_embargo(self):
        """Test bulk embargo extending"""
        tomorrow = date.today() + timedelta(1)
        next_month = date.today() + timedelta(30)
        user = ProfessionalUserFactory()
        other_foia = FOIARequestFactory()
        public_foia = FOIARequestFactory(
            composer__user=user, embargo_status="public", status="ack"
        )
        embargo_foia = FOIARequestFactory(
            composer__user=user, embargo_status="embargo", status="ack"
        )
        embargo_done_foia = FOIARequestFactory(
            composer__user=user,
            embargo_status="embargo",
            status="done",
            date_embargo=tomorrow,
        )

        MyRequestList()._extend_embargo(
            FOIARequest.objects.filter(
                pk__in=[
                    other_foia.pk,
                    public_foia.pk,
                    embargo_foia.pk,
                    embargo_done_foia.pk,
                ]
            ),
            user,
            {},
        )

        other_foia.refresh_from_db()
        public_foia.refresh_from_db()
        embargo_foia.refresh_from_db()
        embargo_done_foia.refresh_from_db()

        assert other_foia.embargo_status == "public"
        assert public_foia.embargo_status == "embargo"
        assert public_foia.date_embargo is None
        assert embargo_foia.embargo_status == "embargo"
        assert embargo_foia.date_embargo is None
        assert embargo_done_foia.embargo_status == "embargo"
        assert embargo_done_foia.date_embargo == next_month

    def test_remove_embargo(self):
        """Test bulk embargo removing"""
        tomorrow = date.today() + timedelta(1)
        user = ProfessionalUserFactory()
        other_foia = FOIARequestFactory()
        public_foia = FOIARequestFactory(
            composer__user=user, embargo_status="public", status="ack"
        )
        embargo_foia = FOIARequestFactory(
            composer__user=user, embargo_status="embargo", status="ack"
        )
        embargo_done_foia = FOIARequestFactory(
            composer__user=user,
            embargo_status="embargo",
            status="done",
            date_embargo=tomorrow,
        )

        MyRequestList()._remove_embargo(
            FOIARequest.objects.filter(
                pk__in=[
                    other_foia.pk,
                    public_foia.pk,
                    embargo_foia.pk,
                    embargo_done_foia.pk,
                ]
            ),
            user,
            {},
        )

        other_foia.refresh_from_db()
        public_foia.refresh_from_db()
        embargo_foia.refresh_from_db()
        embargo_done_foia.refresh_from_db()

        assert other_foia.embargo_status == "public"
        assert public_foia.embargo_status == "public"
        assert embargo_foia.embargo_status == "public"
        assert embargo_done_foia.embargo_status == "public"

    def test_perm_embargo(self):
        """Test bulk permanent embargo"""
        tomorrow = date.today() + timedelta(1)
        user = OrganizationUserFactory()
        other_foia = FOIARequestFactory()
        public_foia = FOIARequestFactory(
            composer__user=user, embargo_status="public", status="ack"
        )
        embargo_foia = FOIARequestFactory(
            composer__user=user, embargo_status="embargo", status="ack"
        )
        embargo_done_foia = FOIARequestFactory(
            composer__user=user,
            embargo_status="embargo",
            status="done",
            date_embargo=tomorrow,
        )

        MyRequestList()._perm_embargo(
            FOIARequest.objects.filter(
                pk__in=[
                    other_foia.pk,
                    public_foia.pk,
                    embargo_foia.pk,
                    embargo_done_foia.pk,
                ]
            ),
            user,
            {},
        )

        other_foia.refresh_from_db()
        public_foia.refresh_from_db()
        embargo_foia.refresh_from_db()
        embargo_done_foia.refresh_from_db()

        assert other_foia.embargo_status == "public"
        assert public_foia.embargo_status == "embargo"
        assert embargo_foia.embargo_status == "embargo"
        assert embargo_done_foia.embargo_status == "permanent"

    def test_projects(self):
        """Test bulk add to projects"""
        user = UserFactory()
        foia = FOIARequestFactory(composer__user=user)
        proj = ProjectFactory()
        proj.contributors.add(user)

        MyRequestList()._project(
            FOIARequest.objects.filter(pk=foia.pk), user, {"projects": [proj.pk]}
        )

        foia.refresh_from_db()

        assert proj in foia.projects.all()

    def test_tags(self):
        """Test bulk add tags"""
        user = UserFactory()
        foia = FOIARequestFactory(composer__user=user)

        MyRequestList()._tags(
            FOIARequest.objects.filter(pk=foia.pk),
            user,
            QueryDict("tags=red&tags=blue"),
        )

        foia.refresh_from_db()

        tags = [t.name for t in foia.tags.all()]

        assert "red" in tags
        assert "blue" in tags

    def test_share(self):
        """Test bulk sharing"""
        user = UserFactory()
        share_user = UserFactory()
        foia = FOIARequestFactory(composer__user=user)

        MyRequestList()._share(
            FOIARequest.objects.filter(pk=foia.pk),
            user,
            {"access": "edit", "users": [share_user.pk]},
        )

        foia.refresh_from_db()

        assert share_user in foia.edit_collaborators.all()
        assert share_user not in foia.read_collaborators.all()

    def test_autofollowup_on(self):
        """Test bulk autofollowup enabling"""
        user = UserFactory()
        on_foia = FOIARequestFactory(composer__user=user, disable_autofollowups=False)
        off_foia = FOIARequestFactory(composer__user=user, disable_autofollowups=True)

        MyRequestList()._autofollowup_on(
            FOIARequest.objects.filter(pk__in=[on_foia.pk, off_foia.pk]), user, {}
        )

        on_foia.refresh_from_db()
        off_foia.refresh_from_db()

        assert not on_foia.disable_autofollowups
        assert not off_foia.disable_autofollowups

    def test_autofollowup_off(self):
        """Test bulk autofollowup disabling"""
        user = UserFactory()
        on_foia = FOIARequestFactory(composer__user=user, disable_autofollowups=False)
        off_foia = FOIARequestFactory(composer__user=user, disable_autofollowups=True)

        MyRequestList()._autofollowup_off(
            FOIARequest.objects.filter(pk__in=[on_foia.pk, off_foia.pk]), user, {}
        )

        on_foia.refresh_from_db()
        off_foia.refresh_from_db()

        assert on_foia.disable_autofollowups
        assert off_foia.disable_autofollowups


class TestRawEmail(TestCase):
    """Tests the raw email view"""

    def setUp(self):
        """Set up for tests"""
        self.comm = FOIACommunicationFactory()
        self.request_factory = RequestFactory()
        self.url = reverse("foia-raw", kwargs={"idx": self.comm.id})
        self.view = raw

    def test_raw_email_view(self):
        """All users should be able to view raw emails"""
        free_user = self.comm.foia.user
        request = self.request_factory.get(self.url)
        request = mock_middleware(request)
        request.user = free_user
        response = self.view(request, self.comm.id)
        assert response.status_code == 200


class TestFOIACrowdfunding(TestCase):
    """Tests for FOIA Crowdfunding"""

    def setUp(self):
        self.foia = FOIARequestFactory(status="payment")
        self.url = reverse(
            "foia-crowdfund",
            args=(
                self.foia.jurisdiction.slug,
                self.foia.jurisdiction.id,
                self.foia.slug,
                self.foia.id,
            ),
        )
        self.request_factory = RequestFactory()
        self.view = crowdfund_request

    def get_res(self, user):
        """Returns a GET response from the endpoint."""
        if user is None:
            user = AnonymousUser()
        request = self.request_factory.get(self.url)
        request.user = user
        request = mock_middleware(request)
        return self.view(request, self.foia.pk)

    def post_res(self, user, data):
        """Returns a POST response from the endpoint."""
        if user is None:
            user = AnonymousUser()
        request = self.request_factory.post(self.url, data)
        request.user = user
        request = mock_middleware(request)
        return self.view(request, self.foia.pk)

    def test_crowdfund_url(self):
        """Crowdfund creation should use the /crowdfund endpoint of a request."""
        expected_url = (
            "/foi/"
            + self.foia.jurisdiction.slug
            + "-"
            + str(self.foia.jurisdiction.id)
            + "/"
            + self.foia.slug
            + "-"
            + str(self.foia.id)
            + "/crowdfund/"
        )
        assert (
            self.url == expected_url
        ), f"Crowdfund URL <{self.url}> should match expected URL <{expected_url}>"

    def test_crowdfund_view(self):
        """The url should actually resolve to a view."""
        resolver = resolve(self.url)
        assert (
            resolver.view_name == "foia-crowdfund"
        ), f'Crowdfund view name "{resolver.view_name}" should match "foia-crowdfund"'

    def test_crowdfund_view_requires_login(self):
        """Logged out users should be redirected to the login page"""
        response = self.get_res(None)
        assert response.status_code, 302
        assert response.url == "/accounts/login/?next=%s" % self.url

    def test_crowdfund_view_allows_owner(self):
        """Request owners may create a crowdfund on their request."""
        response = self.get_res(self.foia.user)
        assert response.status_code == 200, (
            "Above all else crowdfund should totally respond with a 200 OK if"
            " logged in user owns the request. (Responds with %d)"
            % response.status_code
        )

    def test_crowdfund_view_requires_owner(self):
        """Users who are not the owner cannot start a crowdfund on a request."""
        not_owner = UserFactory()
        response = self.get_res(not_owner)
        assert response.status_code == 302, (
            "Crowdfund should respond with a 302 redirect if logged in"
            " user is not the owner. (Responds with %d)" % response.status_code
        )

    def test_crowdfund_view_allows_staff(self):
        """Staff members are the exception to the above rule, they can do whatevs."""
        staff_user = UserFactory(is_staff=True)
        response = self.get_res(staff_user)
        assert response.status_code == 200, (
            "Crowdfund should respond with a 200 OK if logged in user"
            " is a staff member. (Responds with %d)" % response.status_code
        )

    def test_crowdfund_view_crowdfund_already_exists(self):
        """A crowdfund cannot be created for a request that already has one,
        even if expired."""
        date_due = timezone.now() + datetime.timedelta(30)
        self.foia.crowdfund = Crowdfund.objects.create(date_due=date_due)
        self.foia.save()
        response = self.get_res(self.foia.user)
        assert response.status_code == 302, (
            "If a request already has a crowdfund, trying to create a new one "
            "should respond with 302 status code. (Responds with %d)"
            % response.status_code
        )

    def test_crowdfund_view_payment_not_required(self):
        """A crowdfund can only be created for a request with a status of 'payment'"""
        self.foia.status = "submitted"
        self.foia.save()
        response = self.get_res(self.foia.user)
        assert response.status_code == 302, (
            'If a request does not have a "Payment Required" status, should '
            "respond with a 302 status code. (Responds with %d)" % response.status_code
        )

    def test_crowdfund_creation(self):
        """Creating a crowdfund should associate it with the request."""
        name = "Request Crowdfund"
        description = "A crowdfund"
        payment_required = 100
        payment_capped = True
        date_due = datetime.date.today() + datetime.timedelta(20)
        data = {
            "name": name,
            "description": description,
            "payment_required": payment_required,
            "payment_capped": payment_capped,
            "date_due": date_due,
        }
        response = self.post_res(self.foia.user, data)
        assert response.status_code == 302, "The request should redirect to the FOIA."
        self.foia.refresh_from_db()
        assert (
            self.foia.crowdfund
        ), "The crowdfund should be created and associated with the FOIA."


class TestRequestSharingViews(TestCase):
    """Tests access and implementation of view methods for sharing requests."""

    def setUp(self):
        self.factory = RequestFactory()
        self.foia = FOIARequestFactory()
        self.creator = self.foia.user
        self.editor = UserFactory()
        self.viewer = UserFactory()
        self.staff = UserFactory(is_staff=True)
        self.normie = UserFactory()
        self.foia.add_editor(self.editor)
        self.foia.add_viewer(self.viewer)
        self.foia.save()
        UserFactory(username="MuckrockStaff")

    def reset_access_key(self):
        """Simple helper to reset access key betweeen tests"""
        self.foia.access_key = None
        assert not self.foia.access_key

    def test_access_key_allowed(self):
        """
        A POST request for a private share link should generate and return an
        access key. Editors and staff should be allowed to do this.
        """
        self.reset_access_key()
        data = {"action": "generate_key"}
        request = self.factory.post(self.foia.get_absolute_url(), data)
        request = mock_middleware(request)
        # editors should be able to generate the key
        request.user = self.editor
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        self.foia.refresh_from_db()
        assert response.status_code == 302
        assert self.foia.access_key
        # staff should be able to generate the key
        self.reset_access_key()
        request.user = self.staff
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        self.foia.refresh_from_db()
        assert response.status_code == 302
        assert self.foia.access_key

    def test_access_key_not_allowed(self):
        """Visitors and normies should not be allowed to generate an access key."""
        self.reset_access_key()
        data = {"action": "generate_key"}
        request = self.factory.post(self.foia.get_absolute_url(), data)
        request = mock_middleware(request)
        # viewers should not be able to generate the key
        request.user = self.viewer
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        self.foia.refresh_from_db()
        assert response.status_code == 302
        assert not self.foia.access_key
        # normies should not be able to generate the key
        self.reset_access_key()
        request.user = self.normie
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        self.foia.refresh_from_db()
        assert response.status_code == 302
        assert not self.foia.access_key

    def test_grant_edit_access(self):
        """Editors should be able to add editors."""
        user1 = UserFactory()
        user2 = UserFactory()
        edit_data = {
            "action": "grant_access",
            "users": [user1.pk, user2.pk],
            "access": "edit",
        }
        edit_request = self.factory.post(self.foia.get_absolute_url(), edit_data)
        edit_request = mock_middleware(edit_request)
        edit_request.user = self.editor
        edit_response = Detail.as_view()(
            edit_request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        assert edit_response.status_code == 302
        assert self.foia.has_editor(user1) and self.foia.has_editor(user2)

    def test_grant_view_access(self):
        """Editors should be able to add viewers."""
        user1 = UserFactory()
        user2 = UserFactory()
        view_data = {
            "action": "grant_access",
            "users": [user1.pk, user2.pk],
            "access": "view",
        }
        view_request = self.factory.post(self.foia.get_absolute_url(), view_data)
        view_request = mock_middleware(view_request)
        view_request.user = self.editor
        view_response = Detail.as_view()(
            view_request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        assert view_response.status_code == 302
        assert self.foia.has_viewer(user1) and self.foia.has_viewer(user2)

    def test_demote_editor(self):
        """Editors should be able to demote editors to viewers."""
        user = UserFactory()
        self.foia.add_editor(user)
        assert self.foia.has_editor(user)
        data = {"action": "demote", "user": user.pk}
        request = self.factory.post(self.foia.get_absolute_url(), data)
        request = mock_middleware(request)
        request.user = self.editor
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        assert response.status_code == 302
        assert not self.foia.has_editor(user)
        assert self.foia.has_viewer(user)

    def test_promote_viewer(self):
        """Editors should be able to promote viewers to editors."""
        user = UserFactory()
        self.foia.add_viewer(user)
        assert self.foia.has_viewer(user)
        data = {"action": "promote", "user": user.pk}
        request = self.factory.post(self.foia.get_absolute_url(), data)
        request = mock_middleware(request)
        request.user = self.editor
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        assert response.status_code == 302
        assert not self.foia.has_viewer(user)
        assert self.foia.has_editor(user)

    def test_revoke_edit_access(self):
        """Editors should be able to revoke access from an editor."""
        an_editor = UserFactory()
        self.foia.add_editor(an_editor)
        data = {"action": "revoke_access", "user": an_editor.pk}
        request = self.factory.post(self.foia.get_absolute_url(), data)
        request = mock_middleware(request)
        request.user = self.editor
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        assert response.status_code == 302
        assert not self.foia.has_editor(an_editor)

    def test_revoke_view_access(self):
        """Editors should be able to revoke access from a viewer."""
        a_viewer = UserFactory()
        self.foia.add_viewer(a_viewer)
        data = {"action": "revoke_access", "user": a_viewer.pk}
        request = self.factory.post(self.foia.get_absolute_url(), data)
        request = mock_middleware(request)
        request.user = self.editor
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        assert response.status_code == 302
        assert not self.foia.has_viewer(a_viewer)

    def _post_change_owner(self, actor, target):
        """Helper: POST a change_owner action as `actor`, transferring to `target`."""
        data = {"action": "change_owner", "user": target.pk}
        request = self.factory.post(self.foia.get_absolute_url(), data)
        request = mock_middleware(request)
        request.user = actor
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        # re-read the composer from the DB; the FK isn't reflected by a plain
        # refresh_from_db on the cached foia.composer
        composer = FOIAComposer.objects.get(pk=self.foia.composer.pk)
        return response, composer

    def test_change_owner_editor_denied(self):
        """Editors must not be able to change the owner of a request.

        This is the core regression guard: `change_owner` authorizes on the
        composer's `change` perm (is_owner_composer | is_staff), NOT the
        request's `change` perm (which includes editors)."""
        response, composer = self._post_change_owner(self.editor, self.editor)
        assert response.status_code == 302
        assert (
            composer.user == self.creator
        ), "An editor must not be able to seize ownership of the request."

    def test_change_owner_viewer_denied(self):
        """Viewers must not be able to change the owner."""
        _, composer = self._post_change_owner(self.viewer, self.viewer)
        assert composer.user == self.creator

    def test_change_owner_normie_denied(self):
        """Unrelated users must not be able to change the owner."""
        _, composer = self._post_change_owner(self.normie, self.normie)
        assert composer.user == self.creator

    def test_change_owner_owner_allowed(self):
        """The owner may transfer ownership (confirms we did not over-restrict)."""
        new_owner = UserFactory()
        response, composer = self._post_change_owner(self.creator, new_owner)
        assert response.status_code == 302
        assert composer.user == new_owner

    def test_change_owner_staff_allowed(self):
        """Staff may transfer ownership."""
        new_owner = UserFactory()
        _, composer = self._post_change_owner(self.staff, new_owner)
        assert composer.user == new_owner

    def test_change_owner_editor_denied_multirequest(self):
        """An editor on one request of a multi-request composer must not be able
        to seize the whole composer — the sibling requests must be untouched."""
        sibling = FOIARequestFactory(composer=self.foia.composer)
        assert self.foia.composer.foias.count() > 1
        _, composer = self._post_change_owner(self.editor, self.editor)
        assert composer.user == self.creator
        sibling.refresh_from_db()
        assert (
            sibling.composer.user == self.creator
        ), "Sibling requests sharing the composer must not change owner."

    def test_change_owner_hidden_from_editor(self):
        """The Change Owner control must not be offered to editors in context."""
        request = self.factory.get(self.foia.get_absolute_url())
        request = mock_middleware(request)
        request.user = self.editor
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        assert response.context_data["user_can_change_owner"] is False

    def test_change_owner_shown_to_owner(self):
        """The owner should be offered the Change Owner control."""
        request = self.factory.get(self.foia.get_absolute_url())
        request = mock_middleware(request)
        request.user = self.creator
        response = Detail.as_view()(
            request,
            jurisdiction=self.foia.jurisdiction.slug,
            jidx=self.foia.jurisdiction.id,
            slug=self.foia.slug,
            idx=self.foia.id,
        )
        assert response.context_data["user_can_change_owner"] is True

    def test_form_change_owner_rejects_non_owner(self):
        """FOIAOwnerForm.change_owner must not transfer when called by an editor,
        independent of any view-level guard."""
        self.foia.add_editor(self.editor)
        new_user = UserFactory()
        form = FOIAOwnerForm({"user": new_user.pk})
        assert form.is_valid()
        form.change_owner(self.editor, [self.foia])
        composer = FOIAComposer.objects.get(pk=self.foia.composer.pk)
        assert (
            composer.user == self.creator
        ), "Editor calling the form method directly must not transfer ownership."

    def test_change_owner_removes_new_owner_as_collaborator(self):
        """Transferring to an existing editor must not leave them double-listed,
        and must clear collaborator rows across all sibling requests."""
        sibling = FOIARequestFactory(composer=self.foia.composer)
        self.foia.add_editor(self.editor)
        sibling.add_editor(self.editor)
        _, composer = self._post_change_owner(self.creator, self.editor)
        assert composer.user == self.editor
        self.foia.refresh_from_db()
        sibling.refresh_from_db()
        assert not self.foia.has_editor(self.editor)
        assert not sibling.has_editor(
            self.editor
        ), "New owner should be cleared as collaborator on sibling requests too."


class TestFOIAComposerViews(TestCase):
    """Tests for FOIA Composer views"""

    def setUp(self):
        self.request_factory = RequestFactory()
        self.mocker = requests_mock.Mocker()
        mock_squarelet(self.mocker)
        self.mocker.start()
        self.addCleanup(self.mocker.stop)
        FOIATemplateFactory.create()

    def test_get_create_composer(self):
        """Get the create composer form"""
        request = self.request_factory.get(reverse("foia-create"))
        request.user = UserFactory()
        request = mock_middleware(request)
        response = CreateComposer.as_view()(request)
        assert response.status_code == 200

    def test_get_create_composer_clone(self):
        """Test cloning a composer"""
        clone = FOIARequestFactory()
        request = self.request_factory.get(
            reverse("foia-create") + "?clone={}".format(clone.composer.pk)
        )
        request.user = UserFactory()
        request = mock_middleware(request)
        response = CreateComposer.as_view()(request)
        assert response.status_code == 200
        assert response.context_data["form"].initial["title"] == clone.composer.title

    def test_get_create_composer_anonymous(self):
        """Get the create composer form as an anoynmous user"""
        request = self.request_factory.get(reverse("foia-create"))
        request.user = AnonymousUser()
        request = mock_middleware(request)
        response = CreateComposer.as_view()(request)
        assert response.status_code == 200

    def test_get_create_composer_clone_anonymous(self):
        """Test cloning a composer as an anonymous user"""
        clone = FOIARequestFactory()
        request = self.request_factory.get(
            reverse("foia-create") + "?clone={}".format(clone.composer.pk)
        )
        request.user = AnonymousUser()
        request = mock_middleware(request)
        response = CreateComposer.as_view()(request)
        assert response.status_code == 200
        assert response.context_data["form"].initial["title"] == clone.composer.title

    def test_post_create_composer_anonymous(self):
        """Create a new composer as an anonymous user"""
        agency = AgencyFactory()
        data = {
            "title": "Title",
            "requested_docs": "ABC",
            "agencies": agency.pk,
            "action": "save",
            "register_full_name": "John Doe",
            "register_email": "john@example.com",
            "stripe_pk": "STRIPE_PK",
        }
        request = self.request_factory.post(reverse("foia-create"), data)
        request.user = AnonymousUser()
        request = mock_middleware(request)
        response = CreateComposer.as_view()(request)
        assert response.status_code == 302
        user = User.objects.get(email="john@example.com")
        assert user.composers.get(title="Title")

    def test_get_update_composer(self):
        """Get the update composer form"""
        composer = FOIAComposerFactory()
        request = self.request_factory.get(
            reverse("foia-draft", kwargs={"idx": composer.pk})
        )
        request.user = composer.user
        request = mock_middleware(request)
        response = UpdateComposer.as_view()(request, idx=composer.pk)
        assert response.status_code == 200

    def test_get_update_composer_bad(self):
        """Try to update a composer that can no longer be updated"""
        composer = FOIAComposerFactory(status="filed")
        request = self.request_factory.get(
            reverse("foia-draft", kwargs={"idx": composer.pk})
        )
        request.user = composer.user
        request = mock_middleware(request)
        response = UpdateComposer.as_view()(request, idx=composer.pk)
        assert response.status_code == 302

    def test_get_update_composer_revoke(self):
        """Get the update composer form for a recently submitted composer"""
        composer = FOIAComposerFactory(
            status="submitted", delayed_id="123", datetime_submitted=timezone.now()
        )
        request = self.request_factory.get(
            reverse("foia-draft", kwargs={"idx": composer.pk})
        )
        request.user = composer.user
        request = mock_middleware(request)
        response = UpdateComposer.as_view()(request, idx=composer.pk)
        assert response.status_code == 200
        composer.refresh_from_db()
        assert composer.status == "started"

    def test_post_update_composer(self):
        """Test submitting a composer"""
        composer = FOIAComposerFactory(status="started")
        agency = AgencyFactory()
        data = {
            "title": "Title",
            "requested_docs": "ABC",
            "agencies": agency.pk,
            "action": "submit",
            "stripe_pk": "STRIPE_PK",
        }
        request = self.request_factory.post(
            reverse("foia-draft", kwargs={"idx": composer.pk}), data
        )
        request.user = composer.user
        request = mock_middleware(request)
        response = UpdateComposer.as_view()(request, idx=composer.pk)
        assert response.status_code == 302
        composer.refresh_from_db()
        assert composer.status, "submitted"

    def test_post_delete_update_composer(self):
        """Test deleting a composer"""
        composer = FOIAComposerFactory(status="started")
        data = {"action": "delete"}
        request = self.request_factory.post(
            reverse("foia-draft", kwargs={"idx": composer.pk}), data
        )
        request.user = composer.user
        request = mock_middleware(request)
        response = UpdateComposer.as_view()(request, idx=composer.pk)
        assert response.status_code == 302
        assert not FOIAComposer.objects.filter(pk=composer.pk).exists()

    def test_autosave_good(self):
        """Test a succesful autosave"""
        composer = FOIAComposerFactory(status="started")
        request = self.request_factory.post(
            reverse("foia-autosave", kwargs={"idx": composer.pk}),
            {"title": "New Title", "requested_docs": "ABC"},
        )
        request.user = composer.user
        request = mock_middleware(request)
        response = autosave(request, idx=composer.pk)
        assert response.status_code == 200
        composer.refresh_from_db()
        assert composer.title == "New Title"
        assert composer.requested_docs == "ABC"

    def test_autosave_bad(self):
        """Test a failed autosave"""
        composer = FOIAComposerFactory(status="started")
        request = self.request_factory.post(
            reverse("foia-autosave", kwargs={"idx": composer.pk}),
            {"agencies": "foobar", "requested_docs": "ABC"},
        )
        request.user = composer.user
        request = mock_middleware(request)
        response = autosave(request, idx=composer.pk)
        assert response.status_code == 400

    def test_composer_detail_draft(self):
        """Composer detail view redirects to update page if draft"""
        composer = FOIAComposerFactory(status="started")
        request = self.request_factory.get(
            reverse(
                "foia-composer-detail",
                kwargs={"slug": composer.slug, "idx": composer.pk},
            )
        )
        request.user = composer.user
        request = mock_middleware(request)
        response = ComposerDetail.as_view()(
            request, slug=composer.slug, idx=composer.pk
        )
        assert response.status_code == 302
        assert response.url == reverse("foia-draft", kwargs={"idx": composer.pk})

    def test_composer_detail_draft_bad(self):
        """Composer detail view redirects to update page if draft"""
        composer = FOIAComposerFactory(status="started")
        request = self.request_factory.get(
            reverse(
                "foia-composer-detail",
                kwargs={"slug": composer.slug, "idx": composer.pk},
            )
        )
        request.user = UserFactory()
        request = mock_middleware(request)
        with pytest.raises(Http404):
            ComposerDetail.as_view()(request, slug=composer.slug, idx=composer.pk)

    def test_composer_detail_private(self):
        """Composer is private if no viewable foias"""
        foia = FOIARequestFactory(
            embargo_status="embargo",
            date_embargo=date.today() + timedelta(1),
            composer__status="filed",
        )
        composer = foia.composer
        request = self.request_factory.get(
            reverse(
                "foia-composer-detail",
                kwargs={"slug": composer.slug, "idx": composer.pk},
            )
        )
        request.user = UserFactory()
        request = mock_middleware(request)
        with pytest.raises(Http404):
            ComposerDetail.as_view()(request, slug=composer.slug, idx=composer.pk)

    def test_composer_detail_single(self):
        """Composer redirects to foia page if only a single request"""
        foia = FOIARequestFactory(composer__status="filed")
        composer = foia.composer
        request = self.request_factory.get(
            reverse(
                "foia-composer-detail",
                kwargs={"slug": composer.slug, "idx": composer.pk},
            )
        )
        request.user = UserFactory()
        request = mock_middleware(request)
        response = ComposerDetail.as_view()(
            request, slug=composer.slug, idx=composer.pk
        )
        assert response.status_code == 302
        assert response.url == foia.get_absolute_url()

    def test_composer_detail_single_submitted(self):
        """Composer redirects to foia page if only a single request even
        if it hasn't been filed yet"""
        foia = FOIARequestFactory(
            composer__status="submitted", composer__datetime_submitted=timezone.now()
        )
        composer = foia.composer
        request = self.request_factory.get(
            reverse(
                "foia-composer-detail",
                kwargs={"slug": composer.slug, "idx": composer.pk},
            )
        )
        request.user = UserFactory()
        request = mock_middleware(request)
        response = ComposerDetail.as_view()(
            request, slug=composer.slug, idx=composer.pk
        )
        assert response.status_code == 302
        assert response.url == foia.get_absolute_url()

    def test_composer_detail_multi(self):
        """Composer shows its own page if multiple foias"""
        foia = FOIARequestFactory(composer__status="filed")
        FOIARequestFactory(composer=foia.composer)
        composer = foia.composer
        request = self.request_factory.get(
            reverse(
                "foia-composer-detail",
                kwargs={"slug": composer.slug, "idx": composer.pk},
            )
        )
        request.user = UserFactory()
        request = mock_middleware(request)
        response = ComposerDetail.as_view()(
            request, slug=composer.slug, idx=composer.pk
        )
        assert response.status_code == 200
        assert response.template_name == ["foia/foiacomposer_detail.html"]

    def test_composer_detail_multi_submitted(self):
        """Composer shows its own page if multiple foias"""
        foia = FOIARequestFactory(
            composer__status="submitted", composer__datetime_submitted=timezone.now()
        )
        FOIARequestFactory(composer=foia.composer)
        composer = foia.composer
        request = self.request_factory.get(
            reverse(
                "foia-composer-detail",
                kwargs={"slug": composer.slug, "idx": composer.pk},
            )
        )
        request.user = UserFactory()
        request = mock_middleware(request)
        response = ComposerDetail.as_view()(
            request, slug=composer.slug, idx=composer.pk
        )
        assert response.status_code == 200
        assert response.template_name == ["foia/foiacomposer_detail.html"]


class TestBlockedFromFilingComposerViews(TestCase):
    """A user blocked from filing may not use the composer to file"""

    def setUp(self):
        self.request_factory = RequestFactory()
        self.mocker = requests_mock.Mocker()
        mock_squarelet(self.mocker)
        self.mocker.start()
        self.addCleanup(self.mocker.stop)
        FOIATemplateFactory.create()
        self.user = UserFactory(profile__blocked_from_filing=True)

    def submit_data(self):
        """Post data for an otherwise valid submission"""
        return {
            "title": "Title",
            "requested_docs": "ABC",
            "agencies": AgencyFactory().pk,
            "action": "submit",
            "stripe_pk": "STRIPE_PK",
        }

    def test_get_create_composer(self):
        """A blocked user gets a notice instead of the request form"""
        request = self.request_factory.get(reverse("foia-create"))
        request.user = self.user
        request = mock_middleware(request)
        response = CreateComposer.as_view()(request)
        assert response.status_code == 200
        assert response.context_data["blocked_from_filing"]
        response.render()
        assert b"not able to file new requests" in response.content
        assert reverse("foia-mylist").encode() in response.content
        # the request form itself is gone
        assert b'id="submit_button"' not in response.content
        assert b'name="requested_docs"' not in response.content

    def test_get_create_composer_agency_user(self):
        """An agency user is told which account they are in and how to leave it"""
        agency = AgencyFactory()
        request = self.request_factory.get(reverse("foia-create"))
        request.user = agency.profile.user
        request = mock_middleware(request)
        response = CreateComposer.as_view()(request)
        assert response.status_code == 200
        assert response.context_data["blocked_from_filing"]
        response.render()
        assert f"You are logged in as {agency.name}".encode() in response.content
        assert reverse("acct-logout").encode() in response.content
        assert b'name="requested_docs"' not in response.content

    def test_post_create_composer(self):
        """A blocked user cannot submit a new composer"""
        request = self.request_factory.post(reverse("foia-create"), self.submit_data())
        request.user = self.user
        request = mock_middleware(request)
        response = CreateComposer.as_view()(request)
        assert response.status_code == 200
        assert not FOIAComposer.objects.filter(
            user=self.user, status="submitted"
        ).exists()

    def test_post_update_composer(self):
        """A blocked user cannot submit a draft they already had"""
        composer = FOIAComposerFactory(status="started", user=self.user)
        request = self.request_factory.post(
            reverse("foia-draft", kwargs={"idx": composer.pk}), self.submit_data()
        )
        request.user = self.user
        request = mock_middleware(request)
        response = UpdateComposer.as_view()(request, idx=composer.pk)
        assert response.status_code == 200
        composer.refresh_from_db()
        assert composer.status == "started"
