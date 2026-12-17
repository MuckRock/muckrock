"""
Tests for the FOIA Composer
"""

# pylint: disable=protected-access

# Django
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.http import QueryDict
from django.test import TestCase, override_settings

# Third Party
import pytest

# MuckRock
from muckrock.core.factories import AgencyFactory, UserFactory
from muckrock.foia.constants import AGENCY_USER_MESSAGE, BLOCKED_FROM_FILING_MESSAGE
from muckrock.foia.exceptions import BlockedFromFilingError
from muckrock.foia.factories import (
    FOIAComposerFactory,
    FOIARequestFactory,
    FOIATemplateFactory,
)
from muckrock.foia.forms.composers import BaseComposerForm
from muckrock.foia.models import FOIAComposer
from muckrock.jurisdiction.factories import (
    LocalJurisdictionFactory,
    StateJurisdictionFactory,
)
from muckrock.organization.factories import MembershipFactory, OrganizationFactory


class TestFOIAComposer(TestCase):
    """Test the foia composer"""

    def test_return_requests(self):
        """Test return requests"""
        composer = FOIAComposerFactory(
            status="submitted", num_monthly_requests=2, num_reg_requests=3
        )
        composer.organization.number_requests = 100
        composer.organization.monthly_requests = 50
        composer.organization.save()
        composer._return_requests({"regular": 2, "monthly": 1})
        composer.refresh_from_db()
        assert composer.num_reg_requests == 1
        assert composer.num_monthly_requests == 1
        assert composer.organization.number_requests == 102
        assert composer.organization.monthly_requests == 51

    def test_calc_return_requests(self):
        """Test calculating the return requests"""
        composer = FOIAComposerFactory(
            status="submitted",
            agencies=AgencyFactory.create_batch(6),
            num_monthly_requests=2,
            num_reg_requests=3,
        )
        values = [(6, 4, 2), (5, 3, 2), (4, 3, 1), (3, 3, 0), (2, 2, 0), (1, 1, 0)]
        for total, reg, monthly in values:
            assert composer._calc_return_requests(total) == {
                "regular": reg,
                "monthly": monthly,
            }

    def test_submit_agency_user(self):
        """An agency user may not submit, even calling submit directly"""
        composer = FOIAComposerFactory(
            status="started",
            user=AgencyFactory().profile.user,
            agencies=AgencyFactory.create_batch(1),
        )
        composer.organization.number_requests = 10
        composer.organization.save()

        with pytest.raises(BlockedFromFilingError):
            composer.submit()

        composer.refresh_from_db()
        assert composer.status == "started"
        assert not composer.foias.exists()

    def test_submit_blocked_from_filing(self):
        """A user blocked from filing may not submit, even calling submit directly"""
        composer = FOIAComposerFactory(
            status="started",
            user=UserFactory(profile__blocked_from_filing=True),
            agencies=AgencyFactory.create_batch(1),
        )
        composer.organization.number_requests = 10
        composer.organization.save()

        with pytest.raises(BlockedFromFilingError):
            composer.submit()

        composer.refresh_from_db()
        assert composer.status == "started"
        assert composer.datetime_submitted is None
        assert not composer.foias.exists()
        # no requests were deducted
        composer.organization.refresh_from_db()
        assert composer.organization.number_requests == 10


class TestFOIAComposerQueryset(TestCase):
    """Test the foia composer queryset"""

    def setUp(self):
        """Create users for each test"""
        self.staff = UserFactory(is_staff=True)
        self.user = UserFactory()
        self.anon = AnonymousUser()

    def test_get_viewable_public(self):
        """Test get viewable for a public composer"""

        FOIARequestFactory(composer__status="filed", embargo_status="public")

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert FOIAComposer.objects.get_viewable(self.user).exists()
        assert FOIAComposer.objects.get_viewable(self.anon).exists()

    def test_get_viewable_embargoed(self):
        """Test get viewable for an embargoed composer"""

        FOIARequestFactory(composer__status="filed", embargo_status="embargo")

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert not FOIAComposer.objects.get_viewable(self.user).exists()
        assert not FOIAComposer.objects.get_viewable(self.anon).exists()

    def test_get_viewable_partial_embargoed(self):
        """Test get viewable for a partially embargoed composer"""

        foia = FOIARequestFactory(composer__status="filed", embargo_status="embargo")
        FOIARequestFactory(composer=foia.composer, embargo_status="public")

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert FOIAComposer.objects.get_viewable(self.user).exists()
        assert FOIAComposer.objects.get_viewable(self.anon).exists()

    def test_get_viewable_draft(self):
        """Test get viewable for a draft composer"""

        FOIAComposerFactory(status="started")

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert not FOIAComposer.objects.get_viewable(self.user).exists()
        assert not FOIAComposer.objects.get_viewable(self.anon).exists()

    def test_get_viewable_owner(self):
        """Test get viewable for the composer owner"""

        FOIARequestFactory(
            composer__status="filed",
            embargo_status="embargo",
            composer__user=self.user,
        )

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert FOIAComposer.objects.get_viewable(self.user).exists()
        assert not FOIAComposer.objects.get_viewable(self.anon).exists()

    def test_get_viewable_read_collaborator(self):
        """Test get viewable for a read collaborator"""

        foia = FOIARequestFactory(composer__status="filed", embargo_status="embargo")
        foia.add_viewer(self.user)

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert FOIAComposer.objects.get_viewable(self.user).exists()
        assert not FOIAComposer.objects.get_viewable(self.anon).exists()

    def test_get_viewable_edit_collaborator(self):
        """Test get viewable for an edit collaborator"""

        foia = FOIARequestFactory(composer__status="filed", embargo_status="embargo")
        foia.add_editor(self.user)

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert FOIAComposer.objects.get_viewable(self.user).exists()
        assert not FOIAComposer.objects.get_viewable(self.anon).exists()

    def test_get_viewable_org_shared(self):
        """Test get viewable for an org shared composer"""

        org = OrganizationFactory()
        org_user1 = UserFactory(profile__org_share=True)
        org_user2 = UserFactory()
        MembershipFactory(user=org_user1, organization=org, active=False)
        MembershipFactory(user=org_user2, organization=org, active=False)

        FOIARequestFactory(
            composer__status="filed",
            embargo_status="embargo",
            composer__user=org_user1,
            composer__organization=org,
        )

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert not FOIAComposer.objects.get_viewable(self.user).exists()
        assert FOIAComposer.objects.get_viewable(org_user2).exists()
        assert not FOIAComposer.objects.get_viewable(self.anon).exists()

    def test_get_viewable_org_not_shared(self):
        """Test get viewable for an org not shared composer"""

        org = OrganizationFactory()
        org_user1 = UserFactory(profile__org_share=False)
        org_user2 = UserFactory()
        MembershipFactory(user=org_user1, organization=org, active=False)
        MembershipFactory(user=org_user2, organization=org, active=False)

        FOIARequestFactory(
            composer__status="filed",
            embargo_status="embargo",
            composer__user=org_user1,
            composer__organization=org,
        )

        assert FOIAComposer.objects.get_viewable(self.staff).exists()
        assert not FOIAComposer.objects.get_viewable(self.user).exists()
        assert not FOIAComposer.objects.get_viewable(org_user2).exists()
        assert not FOIAComposer.objects.get_viewable(self.anon).exists()


class TestFOIAComposerForm(TestCase):
    """Test FOIA composer form"""

    def test_multi_clone(self):
        """Test cloning a multirequest"""
        foia = FOIARequestFactory(composer__status="filed", embargo_status="public")
        FOIARequestFactory(composer=foia.composer)
        form = BaseComposerForm(
            {"action": "save", "parent": foia.composer.pk, "tags": ""},
            user=foia.composer.user,
            request=None,
        )
        assert form.is_valid()

    def _blocked_user_form(self, action, user=None):
        """A composer form filled out by a user blocked from filing"""
        if user is None:
            user = UserFactory(profile__blocked_from_filing=True)
        agency = AgencyFactory()
        return BaseComposerForm(
            {
                "action": action,
                "title": "Title",
                "requested_docs": "ABC",
                "agencies": [agency.pk],
                "tags": "",
            },
            user=user,
            request=None,
        )

    def test_blocked_from_filing_submit(self):
        """A blocked user may not submit"""
        form = self._blocked_user_form("submit")
        assert not form.is_valid()
        assert BLOCKED_FROM_FILING_MESSAGE in form.non_field_errors()

    def test_agency_user_submit(self):
        """An agency user may not submit, and is told they are the agency"""
        form = self._blocked_user_form("submit", user=AgencyFactory().profile.user)
        assert not form.is_valid()
        assert AGENCY_USER_MESSAGE in form.non_field_errors()

    def test_blocked_from_filing_save(self):
        """A blocked user may still save a draft"""
        form = self._blocked_user_form("save")
        assert form.is_valid()

    def _requested_docs_form(self, requested_docs):
        """A composer form saving the given requested_docs"""
        return BaseComposerForm(
            {"action": "save", "requested_docs": requested_docs, "tags": ""},
            user=UserFactory(),
            request=None,
        )

    def test_requested_docs_over_limit(self):
        """requested_docs over the max length fails validation"""
        form = self._requested_docs_form("a" * (settings.REQUESTED_DOCS_MAX_LENGTH + 1))
        assert not form.is_valid()
        assert "requested_docs" in form.errors

    def test_requested_docs_at_limit(self):
        """requested_docs exactly at the max length passes validation"""
        form = self._requested_docs_form("a" * settings.REQUESTED_DOCS_MAX_LENGTH)
        assert form.is_valid(), form.errors


@pytest.mark.django_db
@pytest.mark.parametrize(
    "setting, user_kind, expected",
    [
        ("off", "staff", False),
        ("staff", "staff", True),
        ("staff", "user", False),
        ("staff", "anonymous", False),
        ("all", "user", True),
        ("all", "anonymous", True),
    ],
)
def test_composer_editor_follows_setting(setting, user_kind, expected):
    """The request text is marked for the editor only for the users the setting names"""
    user = {
        "staff": lambda: UserFactory(is_staff=True),
        "user": UserFactory,
        "anonymous": AnonymousUser,
    }[user_kind]()
    with override_settings(COMPOSER_MARKDOWN_EDITOR=setting):
        form = BaseComposerForm(user=user, request=None)
    rendered = str(form["requested_docs"])
    assert ("data-markdown-editor" in rendered) is expected


@pytest.mark.django_db
def test_composer_form_takes_letters_only_with_the_editor():
    """Only the editor writes the requester's own letters"""
    with override_settings(COMPOSER_MARKDOWN_EDITOR="off"):
        assert (
            "letters" not in BaseComposerForm(user=UserFactory(), request=None).fields
        )
    with override_settings(COMPOSER_MARKDOWN_EDITOR="all"):
        assert "letters" in BaseComposerForm(user=UserFactory(), request=None).fields


@pytest.mark.django_db
@override_settings(COMPOSER_MARKDOWN_EDITOR="all")
@pytest.mark.parametrize(
    "posted, expected",
    [
        (
            '{"agencies": {"12": "Dear { agency name }", "13": "  "},'
            ' "jurisdictions": {"14": "Hi"}}',
            {"agencies": {"12": "Dear { agency name }"}, "jurisdictions": {"14": "Hi"}},
        ),
        ('{"agencies": {"13": " "}}', {}),
        (None, {"agencies": {"9": "Kept"}}),
        ('{"agencies": {"Texas": "Dear"}}', "error"),
        ('{"12": "Dear"}', "error"),
        ('{"agencies": ["Dear"]}', "error"),
        ('["Dear"]', "error"),
    ],
)
def test_composer_form_cleans_letters(posted, expected):
    """Letters are text by agency pk and by jurisdiction pk; blank ones are
    dropped, and a form without them keeps the saved ones"""
    composer = FOIAComposerFactory(letters={"agencies": {"9": "Kept"}})
    data = QueryDict(mutable=True)
    data.update({"title": "Title", "action": "save"})
    if posted is not None:
        data["letters"] = posted
    form = BaseComposerForm(data, instance=composer, user=composer.user, request=None)
    form.is_valid()
    if expected == "error":
        assert "letters" in form.errors
    else:
        assert form.cleaned_data["letters"] == expected


@pytest.mark.django_db
def test_request_uses_the_letter_written_for_its_agency_alone():
    """Only the agency a letter was written for is sent it"""
    FOIATemplateFactory.create(template="Template: { requested docs }")
    state = StateJurisdictionFactory()
    police = AgencyFactory(name="State Police", jurisdiction=state)
    courts = AgencyFactory(name="State Courts", jurisdiction=state)
    composer = FOIAComposerFactory(
        requested_docs="Emails",
        letters={
            "agencies": {str(police.pk): "Hi { agency name }:\n\n{ requested docs }"}
        },
    )
    to_police = FOIARequestFactory(composer=composer, agency=police)
    to_courts = FOIARequestFactory(composer=composer, agency=courts)
    sent = to_police.create_initial_communication(composer.user, None)
    assert sent.communication == "Hi State Police:\n\nEmails"
    sent = to_courts.create_initial_communication(composer.user, None)
    assert sent.communication == "Template: Emails"


@pytest.mark.django_db
def test_request_uses_its_states_letter_unless_its_agency_has_its_own():
    """A state's letter goes to its agencies without letters of their own, but
    not to a city with its own template"""
    FOIATemplateFactory.create(template="Template: { requested docs }")
    state = StateJurisdictionFactory()
    city = LocalJurisdictionFactory(parent=state)
    FOIATemplateFactory.create(name="City", jurisdiction=city)
    police = AgencyFactory(name="State Police", jurisdiction=state)
    courts = AgencyFactory(name="State Courts", jurisdiction=state)
    city_police = AgencyFactory(name="City Police", jurisdiction=city)
    composer = FOIAComposerFactory(
        requested_docs="Emails",
        letters={
            "agencies": {str(police.pk): "Police: { requested docs }"},
            "jurisdictions": {
                str(state.pk): "State: { requested docs }",
                str(city.pk): "City: { requested docs }",
            },
        },
    )
    sent = {
        agency.name: FOIARequestFactory(composer=composer, agency=agency)
        .create_initial_communication(composer.user, None)
        .communication
        for agency in (police, courts, city_police)
    }
    assert sent == {
        "State Police": "Police: Emails",
        "State Courts": "State: Emails",
        "City Police": "City: Emails",
    }
