"""
Tests for Agency application
"""

# Django
from django.contrib.auth.models import AnonymousUser
from django.http import Http404
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils.html import strip_tags

# Standard Library
import json

# Third Party
import pytest

# MuckRock
from muckrock.agency.forms import AgencyForm
from muckrock.agency.models import Agency
from muckrock.agency.views import AgencyList, boilerplate, contact_info, detail
from muckrock.communication.factories import EmailAddressFactory, PhoneNumberFactory
from muckrock.core.factories import (
    AgencyEmailFactory,
    AgencyFactory,
    AgencyPhoneFactory,
    ProfessionalUserFactory,
    UserFactory,
)
from muckrock.core.test_utils import http_get_response, mock_middleware
from muckrock.foia.factories import (
    FOIAComposerFactory,
    FOIARequestFactory,
    FOIATemplateFactory,
)
from muckrock.jurisdiction.factories import (
    LocalJurisdictionFactory,
    StateJurisdictionFactory,
)


class TestAgencyUnit(TestCase):
    """Unit tests for Agencies"""

    def setUp(self):
        """Set up tests"""
        self.agency1 = AgencyFactory(
            fax__phone__number="1-987-654-3211",
            email__email__email="test@agency1.gov",
            other_emails="other_a@agency1.gov, other_b@agency1.gov",
        )
        self.agency2 = AgencyFactory(fax__phone__number="987.654.3210")
        self.agency3 = AgencyFactory(email=None)

    def test_agency_url(self):
        """Test Agency model's get_absolute_url method"""
        assert self.agency1.get_absolute_url() == reverse(
            "agency-detail",
            kwargs={
                "idx": self.agency1.pk,
                "slug": self.agency1.slug,
                "jurisdiction": self.agency1.jurisdiction.slug,
                "jidx": self.agency1.jurisdiction.pk,
            },
        )

    def test_agency_get_email(self):
        """Test the get emails method"""
        assert self.agency1.get_emails().first().email == "test@agency1.gov"
        assert self.agency3.get_emails().first() is None

    def test_agency_get_faxes(self):
        """Test the ganecy get faces method"""
        assert self.agency2.get_faxes().first().number.as_national == "(987) 654-3210"

    def test_agency_get_emails(self):
        """Test get emails method"""
        assert set(e.email for e in self.agency1.get_emails(email_type="cc")) == set(
            ["other_a@agency1.gov", "other_b@agency1.gov"]
        )

    def test_agency_get_proxy_info(self):
        """Test an agencies get_proxy_info method"""
        agency_ = AgencyFactory()
        proxy_info = agency_.get_proxy_info()
        assert not proxy_info["proxy"]
        assert not proxy_info["missing_proxy"]
        assert "from_user" not in proxy_info
        assert "warning" not in proxy_info

        agency_ = AgencyFactory(requires_proxy=True)
        proxy_info = agency_.get_proxy_info()
        assert proxy_info["proxy"]
        assert proxy_info["missing_proxy"]
        assert "from_user" not in proxy_info
        assert "warning" in proxy_info

        proxy = UserFactory(
            profile__proxy=True, profile__state=agency_.jurisdiction.legal.abbrev
        )
        proxy_info = agency_.get_proxy_info()
        assert proxy_info["proxy"]
        assert not proxy_info["missing_proxy"]
        assert proxy_info["from_user"] == proxy
        assert "warning" in proxy_info

    def test_agency_relations(self):
        """Pins the number of relations
        If we add a relation we must take into account how we want to handle it during
        a merge
        """
        # Relations pointing to the Agency model
        assert (
            len(
                [
                    f
                    for f in Agency._meta.get_fields()
                    if f.is_relation and f.auto_created
                ]
            )
            == 19
        )
        # Many to many relations defined on the agency model
        assert (
            len(
                [
                    f
                    for f in Agency._meta.get_fields()
                    if f.many_to_many and not f.auto_created
                ]
            )
            == 4
        )

    def test_agency_merge(self):
        """Test agency merging"""
        good_agency = AgencyFactory(status="approved", email=None, fax=None)
        bad_agency = AgencyFactory(status="approved", email=None, fax=None)
        appeal_agency = AgencyFactory(appeal_agency=bad_agency)
        foia = FOIARequestFactory(agency=bad_agency)
        composer = FOIAComposerFactory(agencies=[bad_agency])
        user = UserFactory()

        email = EmailAddressFactory()
        AgencyEmailFactory(agency=good_agency, email=email, email_type="to")
        AgencyEmailFactory(agency=bad_agency, email=email, email_type="cc")

        fax1 = PhoneNumberFactory()
        fax2 = PhoneNumberFactory()
        AgencyPhoneFactory(agency=good_agency, phone=fax1, request_type="primary")
        AgencyPhoneFactory(agency=bad_agency, phone=fax2, request_type="primary")

        good_agency.merge(bad_agency, user)

        bad_agency.refresh_from_db()
        appeal_agency.refresh_from_db()
        foia.refresh_from_db()
        composer.refresh_from_db()

        assert bad_agency.status == "rejected"
        assert foia.agency == good_agency
        assert composer.agencies.first() == good_agency
        assert appeal_agency.appeal_agency == good_agency

        # email that already exists is not copied over
        assert good_agency.emails.count() == 1
        assert good_agency.agencyemail_set.first().email_type == "to"

        # phone number that doesnt exist is copied over
        assert good_agency.phones.count() == 2
        # existing phone number is unaffected
        assert good_agency.agencyphone_set.filter(
            phone=fax1, request_type="primary"
        ).exists()
        # its type is set to none when copied over
        assert good_agency.agencyphone_set.filter(
            phone=fax2, request_type="none"
        ).exists()

        assert good_agency.name in bad_agency.notes
        assert str(good_agency.pk) in bad_agency.notes
        assert user.username in bad_agency.notes


class TestAgencyManager(TestCase):
    """Tests for the Agency object manager"""

    def setUp(self):
        self.agency1 = AgencyFactory()
        self.agency2 = AgencyFactory(jurisdiction=self.agency1.jurisdiction)
        self.agency3 = AgencyFactory(
            jurisdiction=self.agency1.jurisdiction, status="pending"
        )

    def test_get_approved(self):
        """Manager should return all approved agencies"""
        agencies = Agency.objects.get_approved()
        assert self.agency1 in agencies
        assert self.agency2 in agencies
        assert self.agency3 not in agencies

    def test_get_siblings(self):
        """Manager should return all siblings to a given agency"""
        agencies = Agency.objects.get_siblings(self.agency1)
        assert (
            self.agency1 not in agencies
        ), "The given agency shouldn't be its own sibling."
        assert self.agency2 in agencies
        assert (
            self.agency3 not in agencies
        ), "Unapproved agencies shouldn't be siblings."


class TestAgencyViews(TestCase):
    """Tests for Agency views"""

    def setUp(self):
        self.agency = AgencyFactory()
        self.url = self.agency.get_absolute_url()
        self.view = detail
        self.user = UserFactory()
        self.kwargs = {
            "jurisdiction": self.agency.jurisdiction.slug,
            "jidx": self.agency.jurisdiction.id,
            "slug": self.agency.slug,
            "idx": self.agency.id,
        }

    def test_approved_ok(self):
        """An approved agency should return an 200 response."""
        response = http_get_response(self.url, self.view, self.user, **self.kwargs)
        assert response.status_code == 200

    def test_unapproved_not_found(self):
        """An unapproved agency should return a 404 response."""
        self.agency.status = "pending"
        self.agency.save()
        with pytest.raises(Http404):
            http_get_response(self.url, self.view, self.user, **self.kwargs)

    def test_list(self):
        """The list should only contain approved agencies"""
        approved_agency = AgencyFactory()
        unapproved_agency = AgencyFactory(status="pending")
        response = http_get_response(reverse("agency-list"), AgencyList.as_view())
        agency_list = response.context_data["object_list"]
        assert approved_agency in agency_list, "Approved agencies should be listed."
        assert (
            unapproved_agency not in agency_list
        ), "Unapproved agencies should not be listed."

    def test_boilerplate(self):
        """Test the boilerplate ajax view"""
        FOIATemplateFactory.create()
        agencies = AgencyFactory.create_batch(2)
        request = RequestFactory().get(
            reverse("agency-boilerplate"), {"agencies": [a.pk for a in agencies]}
        )
        request = mock_middleware(request)
        request.user = UserFactory(profile__full_name="John Doe")
        response = boilerplate(request)
        assert response.status_code == 200
        data = json.loads(response.content)
        assert "{ law name }" in data["intro"]
        assert "{ days }" in data["outro"]
        assert "{ closing }" in data["outro"]

    def test_contact_info_anonymous(self):
        """Test the contact_info ajax view"""
        agency = AgencyFactory()

        request = RequestFactory().get(
            reverse("agency-contact-info", kwargs={"idx": agency.pk})
        )
        request = mock_middleware(request)
        request.user = AnonymousUser()
        response = contact_info(request, agency.pk)
        assert response.status_code == 200
        data = json.loads(response.content)
        assert data["type"] == "email"

    def test_contact_info(self):
        """Test the contact_info ajax view"""
        agency = AgencyFactory()

        request = RequestFactory().get(
            reverse("agency-contact-info", kwargs={"idx": agency.pk})
        )
        request = mock_middleware(request)
        request.user = ProfessionalUserFactory()
        response = contact_info(request, agency.pk)
        assert response.status_code == 200
        data = json.loads(response.content)
        assert data["email"] == str(agency.email)


class TestAgencyForm(TestCase):
    """Tests the AgencyForm"""

    def setUp(self):
        self.agency = AgencyFactory()
        self.form = AgencyForm(
            {
                "name": self.agency.name,
                "jurisdiction": self.agency.jurisdiction.pk,
                "portal_type": "other",
            },
            instance=self.agency,
        )

    def test_validate_empty_form(self):
        """The form should have a name, at least"""
        assert not AgencyForm().is_valid(), "Empty AgencyForm should not validate."

    def test_instance_form(self):
        """The form should validate given only instance data"""
        assert self.form.is_valid()


class TestAgencyComposerAutocomplete(TestCase):
    """Creating a new agency from the composer's agency search"""

    def test_creates_a_pending_agency_in_the_named_jurisdiction(self):
        boston = LocalJurisdictionFactory()
        self.client.force_login(UserFactory())

        response = self.client.post(
            reverse("agency-composer-autocomplete"),
            {"text": "police department, Boston, MA"},
        )

        assert response.status_code == 200
        agency = Agency.objects.get(pk=response.json()["id"])
        assert agency.name == "Police Department"
        assert agency.jurisdiction == boston
        assert agency.status == "pending"

    def _search_result(self, agency):
        """The rendered autocomplete result for the agency"""
        self.client.force_login(UserFactory())
        response = self.client.get(
            reverse("agency-composer-autocomplete"), {"q": agency.name}
        )
        return next(r for r in response.json()["results"] if r["id"] == str(agency.pk))

    def test_proxy_agency_without_a_proxy_shows_a_residency_requirement_badge(self):
        agency = AgencyFactory(requires_proxy=True)

        result = self._search_result(agency)

        for label in (result["text"], result["selected_text"]):
            assert "Residency Requirement" in label
            assert "Residents Only" not in label
            assert "local volunteer will file" not in label

    def test_residency_badge_explains_itself_in_a_tooltip(self):
        agency = AgencyFactory(requires_proxy=True)

        result = self._search_result(agency)

        for label in (result["text"], result["selected_text"]):
            assert 'title="This agency doesn&#x27;t accept out of state' in label
            assert "we don&#x27;t have a volunteer filer in Massachusetts" in label
            assert "your request will likely be rejected" in label
            assert 'class="exempt-note"' not in label

    def test_only_the_selected_residency_badge_takes_keyboard_focus(self):
        agency = AgencyFactory(requires_proxy=True)

        result = self._search_result(agency)

        note_id = f"residency-note-{agency.pk}"
        assert 'tabindex="0"' in result["selected_text"]
        assert f'aria-describedby="{note_id}"' in result["selected_text"]
        assert f'id="{note_id}"' in result["selected_text"]
        # Options in the dropdown list are navigated from the search box
        assert "tabindex" not in result["text"]
        assert "aria-describedby" not in result["text"]

    def test_proxy_agency_with_a_proxy_promises_a_volunteer_filer(self):
        agency = AgencyFactory(requires_proxy=True)
        UserFactory(profile__proxy=True, profile__state=agency.jurisdiction.abbrev)

        result = self._search_result(agency)

        assert "Proxy Required" in result["text"]
        assert "local volunteer will file" in result["text"]
        assert "Residency Requirement" not in result["text"]
        assert "likely be rejected" not in result["text"]


class TestComposerProxyWarning(TestCase):
    """The composer warns about agencies that need an in-state requester when we
    have no proxy for their state"""

    def setUp(self):
        FOIATemplateFactory.create()

    def _proxy_warning(self, *agencies):
        request = RequestFactory().get(
            reverse("agency-boilerplate"), {"agencies": [a.pk for a in agencies]}
        )
        request = mock_middleware(request)
        request.user = UserFactory()
        return json.loads(boilerplate(request).content)["proxy_warning"]

    def _plain_text(self, warning):
        """The warning with its markup removed"""
        return " ".join(strip_tags(warning).split())

    def test_warns_when_the_state_has_no_proxy(self):
        agency = AgencyFactory(requires_proxy=True)

        warning = self._plain_text(self._proxy_warning(agency))

        assert (
            "Requests to Massachusetts agencies require in-state residency, and we "
            "currently don't have a volunteer who can file them for you."
        ) in warning
        assert "your request will likely be rejected" in warning
        assert agency.name not in warning

    def test_links_the_state_to_its_place_page(self):
        agency = AgencyFactory(requires_proxy=True)

        warning = self._proxy_warning(agency)

        assert f'<a href="{agency.jurisdiction.get_absolute_url()}"' in warning
        assert ">Massachusetts</a>" in warning

    def test_links_to_the_help_docs(self):
        warning = self._proxy_warning(AgencyFactory(requires_proxy=True))

        assert 'href="https://help.muckrock.com/' in warning
        assert "Learn more about residency requirements" in warning

    def test_names_the_state_for_a_local_agency(self):
        agency = AgencyFactory(
            jurisdiction=LocalJurisdictionFactory(), requires_proxy=True
        )

        warning = self._plain_text(self._proxy_warning(agency))

        assert "Requests to Massachusetts agencies" in warning
        assert "Boston" not in warning

    def test_warns_when_the_jurisdiction_always_requires_a_proxy(self):
        agency = AgencyFactory(jurisdiction=StateJurisdictionFactory(always_proxy=True))

        assert "likely be rejected" in self._proxy_warning(agency)

    def test_no_warning_when_the_state_has_a_proxy(self):
        agency = AgencyFactory(requires_proxy=True)
        UserFactory(profile__proxy=True, profile__state=agency.jurisdiction.abbrev)

        assert self._proxy_warning(agency) == ""

    def test_no_warning_when_the_agency_does_not_require_a_proxy(self):
        assert self._proxy_warning(AgencyFactory()) == ""

    def test_no_warning_when_no_agencies_are_selected(self):
        assert self._proxy_warning() == ""

    def test_names_only_the_states_missing_a_proxy(self):
        missing = AgencyFactory(requires_proxy=True)
        texas = StateJurisdictionFactory(name="Texas", abbrev="TX")
        covered = AgencyFactory(jurisdiction=texas, requires_proxy=True)
        UserFactory(profile__proxy=True, profile__state="TX")

        warning = self._plain_text(self._proxy_warning(missing, covered))

        assert "Requests to Massachusetts agencies" in warning
        assert "Texas" not in warning

    def test_names_a_state_once_however_many_of_its_agencies_are_selected(self):
        agencies = AgencyFactory.create_batch(3, requires_proxy=True)

        warning = self._proxy_warning(*agencies)

        assert warning.count(agencies[0].jurisdiction.get_absolute_url()) == 1

    def test_joins_two_states_with_and(self):
        agencies = self._agencies_in(["Kentucky", "KY"], ["Arkansas", "AR"])

        warning = self._plain_text(self._proxy_warning(*agencies))

        assert "Requests to Arkansas and Kentucky agencies require" in warning

    def test_joins_three_states_in_a_serial_list(self):
        agencies = self._agencies_in(
            ["Tennessee", "TN"], ["Kentucky", "KY"], ["Arkansas", "AR"]
        )

        warning = self._plain_text(self._proxy_warning(*agencies))

        assert (
            "Requests to Arkansas, Kentucky, and Tennessee agencies require" in warning
        )

    def _agencies_in(self, *states):
        """A proxy-requiring agency in each (name, abbrev) state, with no proxies"""
        return [
            AgencyFactory(
                jurisdiction=StateJurisdictionFactory(name=name, abbrev=abbrev),
                requires_proxy=True,
            )
            for name, abbrev in states
        ]
