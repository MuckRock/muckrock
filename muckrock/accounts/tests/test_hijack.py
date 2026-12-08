"""
Tests for staff impersonating users with django-hijack
"""

# Django
from django.contrib.auth import SESSION_KEY
from django.test import TestCase
from django.urls import reverse

# MuckRock
from muckrock.accounts.permissions import can_hijack
from muckrock.core.factories import UserFactory
from muckrock.foia.factories import FOIAComposerFactory


class TestCanHijack(TestCase):
    """Who may impersonate whom"""

    def setUp(self):
        self.superuser = UserFactory(is_staff=True, is_superuser=True)
        self.staff = UserFactory(is_staff=True)
        self.user = UserFactory()

    def test_superuser_can_hijack_anyone(self):
        """Superusers may impersonate users, staff and other superusers"""
        other_superuser = UserFactory(is_staff=True, is_superuser=True)
        for hijacked in (self.user, self.staff, other_superuser):
            assert can_hijack(hijacker=self.superuser, hijacked=hijacked)

    def test_staff_can_hijack_users_and_not_staff(self):
        """Staff may impersonate users but not other staff"""
        other_staff = UserFactory(is_staff=True)
        assert can_hijack(hijacker=self.staff, hijacked=self.user)
        assert not can_hijack(hijacker=self.staff, hijacked=other_staff)

    def test_staff_cannot_hijack_superusers(self):
        """Staff may not impersonate a superuser"""
        assert not can_hijack(hijacker=self.staff, hijacked=self.superuser)

    def test_users_cannot_hijack(self):
        """A user who isn't staff may not impersonate anyone"""
        assert not can_hijack(hijacker=self.user, hijacked=UserFactory())

    def test_inactive_users_cannot_be_hijacked(self):
        """Nobody may impersonate an inactive user"""
        inactive = UserFactory(is_active=False)
        assert not can_hijack(hijacker=self.superuser, hijacked=inactive)


class TestHijackViews(TestCase):
    """Starting and stopping impersonation"""

    def setUp(self):
        self.staff = UserFactory(is_staff=True)
        self.user = UserFactory()
        # a submitted composer makes the profile page publicly viewable
        FOIAComposerFactory(user=self.user, status="submitted")
        self.profile_url = reverse(
            "acct-profile", kwargs={"username": self.user.username}
        )

    def acquire(self, user):
        """Ask to impersonate a user"""
        return self.client.post(reverse("hijack:acquire"), {"user_pk": user.pk})

    def test_profile_shows_hijack_button_to_staff(self):
        """Staff see a button on a user's profile that posts to hijack"""
        self.client.force_login(self.staff)
        response = self.client.get(self.profile_url)
        self.assertContains(response, reverse("hijack:acquire"))
        self.assertContains(response, f'name="user_pk" value="{self.user.pk}"')

    def test_profile_hides_hijack_button_from_users(self):
        """A user viewing someone else's profile gets no hijack button"""
        self.client.force_login(UserFactory())
        response = self.client.get(self.profile_url)
        assert response.status_code == 200
        self.assertNotContains(response, reverse("hijack:acquire"))

    def test_staff_hijacks_and_releases_user(self):
        """Staff become the user, see a notice, and can switch back"""
        self.client.force_login(self.staff)
        self.acquire(self.user)
        assert self.client.session[SESSION_KEY] == str(self.user.pk)

        response = self.client.get(self.profile_url)
        self.assertContains(response, reverse("hijack:release"))

        self.client.post(reverse("hijack:release"))
        assert self.client.session[SESSION_KEY] == str(self.staff.pk)

    def test_staff_cant_hijack_staff(self):
        """Staff may not impersonate other staff"""
        other_staff = UserFactory(is_staff=True)
        self.client.force_login(self.staff)
        self.acquire(other_staff)
        assert self.client.session[SESSION_KEY] != str(other_staff.pk)

    def test_user_hijack_request_refused(self):
        """A non-staff user posting to hijack directly is refused"""
        hijacker = UserFactory()
        self.client.force_login(hijacker)
        response = self.acquire(self.user)
        assert response.status_code == 403
        assert self.client.session[SESSION_KEY] == str(hijacker.pk)

    def test_staff_cannot_hijack_superuser(self):
        """Staff are refused when trying to impersonate a superuser"""
        superuser = UserFactory(is_staff=True, is_superuser=True)
        self.client.force_login(self.staff)
        response = self.acquire(superuser)
        assert response.status_code == 403
        assert self.client.session[SESSION_KEY] == str(self.staff.pk)
