"""
Test organization views
"""

# Django
from django.template.defaultfilters import date as date_filter
from django.test import Client, TestCase
from django.urls import reverse

# Standard Library
from datetime import date
from uuid import uuid4

# MuckRock
from muckrock.core.factories import UserFactory
from muckrock.organization.factories import MembershipFactory, OrganizationFactory


class OrganizationViewsTests(TestCase):
    """Test the views for the organization app"""

    def setUp(self):
        """Set up models for the organization"""
        self.org = OrganizationFactory()
        self.client = Client()

    def test_index(self):
        """The index should redirect"""
        response = self.client.get(reverse("org-index"))
        assert response.status_code == 200

    def test_detail(self):
        """Detail page should redirect"""
        response = self.client.get(self.org.get_absolute_url())
        assert response.status_code == 200

    def test_an_org_uuid_redirects_to_the_org(self):
        """The UUID resolves to the organization's page"""
        response = self.client.get(reverse("org-uuid", kwargs={"uuid": self.org.uuid}))
        assert response.status_code == 302
        assert response.url == self.org.get_absolute_url()

    def test_an_individual_org_uuid_redirects_to_its_user(self):
        """Individual orgs have no page, so they go to their user's profile"""
        user = UserFactory()
        organization = user.profile.individual_organization
        response = self.client.get(
            reverse("org-uuid", kwargs={"uuid": organization.uuid})
        )
        assert response.status_code == 302
        assert response.url == user.profile.get_absolute_url()

    def test_an_unknown_org_uuid_is_a_404(self):
        """A UUID with no organization is not found"""
        response = self.client.get(reverse("org-uuid", kwargs={"uuid": uuid4()}))
        assert response.status_code == 404


class OrganizationDetailRequestUsageTests(TestCase):
    """Members see what the organization has spent of its monthly allowance"""

    def setUp(self):
        self.refresh_date = date(2026, 12, 1)
        self.org = OrganizationFactory(
            requests_per_month=20,
            monthly_requests=5,
            number_requests=7,
            date_update=self.refresh_date,
        )
        self.member = UserFactory()
        MembershipFactory(user=self.member, organization=self.org, active=False)
        self.client.force_login(self.member)

    def get_detail(self):
        """Fetch the organization's page"""
        response = self.client.get(self.org.get_absolute_url())
        assert response.status_code == 200
        return response

    def test_monthly_balance_is_shown_as_usage_of_the_allowance(self):
        """The balance left is turned into how much of the allowance is used"""
        response = self.get_detail()
        self.assertContains(response, "Monthly requests")
        self.assertContains(response, "15 / 20 used")
        self.assertNotContains(response, "Requests Remaining")

    def test_bar_is_filled_to_the_share_of_the_allowance_used(self):
        """The progress bar has a width, rather than an empty value"""
        response = self.get_detail()
        self.assertContains(response, 'style="width: 75%"')
        self.assertNotContains(response, "width: %")

    def test_purchased_requests_are_reported_apart_from_the_allowance(self):
        """Purchased requests are described as never expiring"""
        self.assertContains(
            self.get_detail(),
            "This organization has <strong>7 requests</strong> that never expire.",
        )

    def test_refresh_date_is_shown_under_the_bar(self):
        """The date the allowance renews is given"""
        self.assertContains(
            self.get_detail(),
            "Request count will refresh on {}.".format(date_filter(self.refresh_date)),
        )

    def test_no_refresh_date_is_claimed_without_one(self):
        """An organization with no renewal date is not told it refreshes on nothing"""
        self.org.date_update = None
        self.org.save()
        self.assertNotContains(self.get_detail(), "will refresh on")

    def test_no_allowance_shows_no_bar_or_refresh_date(self):
        """Without a plan there is nothing to renew, only purchased requests"""
        self.org.requests_per_month = 0
        self.org.monthly_requests = 0
        self.org.save()
        response = self.get_detail()
        self.assertNotContains(response, 'role="progressbar"')
        self.assertNotContains(response, "will refresh on")
        self.assertContains(response, "<strong>7 requests</strong>")

    def test_staff_see_usage_without_being_members(self):
        """Staff can check any organization's balance"""
        self.client.force_login(UserFactory(is_staff=True))
        self.assertContains(self.get_detail(), "15 / 20 used")

    def test_non_members_do_not_see_usage(self):
        """Balances are private to the organization's members"""
        self.client.force_login(UserFactory())
        response = self.get_detail()
        self.assertNotContains(response, "request-usage")
        self.assertNotContains(response, "15 / 20 used")
