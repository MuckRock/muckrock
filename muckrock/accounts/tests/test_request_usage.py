"""
Tests the request balance shown in the profile page sidebar
"""

# Django
from django.test import TestCase
from django.urls import reverse

# MuckRock
from muckrock.core.factories import UserFactory
from muckrock.foia.factories import FOIAComposerFactory
from muckrock.organization.factories import MembershipFactory, OrganizationFactory
from muckrock.organization.models import Organization


def set_balance(org, per_month=0, remaining=0, purchased=0):
    """Set an organization's allowance, monthly balance and purchased balance"""
    Organization.objects.filter(pk=org.pk).update(
        requests_per_month=per_month,
        monthly_requests=remaining,
        number_requests=purchased,
    )


class TestProfileRequestUsage(TestCase):
    """The owner sees what they have spent of their allowance, not just a balance"""

    def setUp(self):
        self.user = UserFactory()
        self.org = self.user.profile.individual_organization
        self.url = reverse("acct-profile", kwargs={"username": self.user.username})
        self.client.force_login(self.user)

    def get_profile(self):
        """Fetch the owner's own profile page"""
        response = self.client.get(self.url)
        assert response.status_code == 200
        return response

    def test_unspent_allowance_reads_as_nothing_used(self):
        """A full monthly balance is not mistaken for an empty allowance"""
        set_balance(self.org, per_month=20, remaining=20)
        response = self.get_profile()
        self.assertContains(response, "Monthly requests")
        self.assertContains(response, "0 / 20 used")
        self.assertContains(response, 'style="width: 0%"')
        self.assertNotContains(response, "Requests Remaining")

    def test_spent_requests_count_against_the_allowance(self):
        """The monthly balance is turned into how much of the allowance is used"""
        set_balance(self.org, per_month=20, remaining=5)
        response = self.get_profile()
        self.assertContains(response, "15 / 20 used")
        self.assertContains(response, 'style="width: 75%"')
        self.assertContains(response, 'class="progress"')

    def test_nearly_spent_allowance_is_flagged(self):
        """The bar warns once 90% of the allowance is used"""
        set_balance(self.org, per_month=20, remaining=2)
        self.assertContains(self.get_profile(), 'class="progress caution"')

    def test_exhausted_allowance_is_called_out(self):
        """Using the whole allowance is said outright and shown as a danger"""
        set_balance(self.org, per_month=20, remaining=0)
        response = self.get_profile()
        self.assertContains(response, "20 / 20 used")
        self.assertContains(response, 'class="progress danger"')
        self.assertContains(response, "You have used all of your monthly requests.")

    def test_purchased_requests_are_described_as_never_expiring(self):
        """Purchased requests are reported apart from the monthly allowance"""
        set_balance(self.org, per_month=20, remaining=20, purchased=7)
        response = self.get_profile()
        self.assertContains(
            response, "You have <strong>7 requests</strong> that never expire."
        )
        self.assertContains(response, "0 / 20 used")

    def test_a_single_purchased_request_is_singular(self):
        """One purchased request reads as one request that never expires"""
        set_balance(self.org, purchased=1)
        self.assertContains(
            self.get_profile(),
            "You have <strong>1 request</strong> that never expires.",
        )

    def test_no_allowance_shows_only_purchased_requests(self):
        """Without a plan there is no monthly allowance to show"""
        set_balance(self.org, purchased=3)
        response = self.get_profile()
        self.assertNotContains(response, "Monthly requests")
        self.assertNotContains(response, 'role="progressbar"')
        self.assertContains(
            response, "You have <strong>3 requests</strong> that never expire."
        )

    def test_nothing_available_says_so(self):
        """A user with no requests at all is told, rather than shown nothing"""
        set_balance(self.org)
        self.assertContains(self.get_profile(), "You have no requests remaining.")

    def test_organization_balance_is_shown_in_the_same_form(self):
        """Each organization gets its own usage, worded for the organization"""
        org = OrganizationFactory(name="Daily Planet")
        MembershipFactory(user=self.user, organization=org, active=False)
        set_balance(org, per_month=50, remaining=30, purchased=3)
        response = self.get_profile()
        self.assertContains(response, "20 / 50 used")
        self.assertContains(
            response,
            "This organization has <strong>3 requests</strong> that never expire.",
        )

    def test_exhausted_organization_allowance_uses_its_pronoun(self):
        """An organization is not told it used all of 'your' requests"""
        org = OrganizationFactory()
        MembershipFactory(user=self.user, organization=org, active=False)
        set_balance(org, per_month=10, remaining=0)
        self.assertContains(
            self.get_profile(),
            "This organization has used all of its monthly requests.",
        )

    def test_other_users_do_not_see_request_usage(self):
        """Balances are private to the account they belong to"""
        set_balance(self.org, per_month=20, remaining=5, purchased=7)
        # a submitted composer makes the profile page publicly viewable
        FOIAComposerFactory(user=self.user, status="submitted")
        self.client.force_login(UserFactory())
        response = self.get_profile()
        self.assertNotContains(response, "request-usage")
        self.assertNotContains(response, "15 / 20 used")
