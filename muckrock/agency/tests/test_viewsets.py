"""Tests for the v1 agency API permissions"""

# Django
from django.contrib.auth.models import Permission
from django.urls import reverse

# Third Party
from rest_framework import status
from rest_framework.test import APITestCase

# MuckRock
from muckrock.agency.models import Agency
from muckrock.core.factories import AgencyFactory, UserFactory


class AgencyViewSetPermissionTests(APITestCase):
    """Only users with agency permissions may change agencies"""

    def setUp(self):
        self.agency = AgencyFactory()
        self.user = UserFactory()
        self.url = reverse("api-agency-detail", kwargs={"pk": self.agency.pk})

    def test_user_can_read(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.get(self.url)
        assert response.status_code == status.HTTP_200_OK

    def test_user_cannot_edit(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.patch(self.url, {"public_notes": "changed"})
        assert response.status_code == status.HTTP_403_FORBIDDEN
        self.agency.refresh_from_db()
        assert self.agency.public_notes != "changed"

    def test_user_cannot_create(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.post(reverse("api-agency-list"), {"name": "New"})
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_user_cannot_delete(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.delete(self.url)
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert Agency.objects.filter(pk=self.agency.pk).exists()

    def test_user_with_permission_can_edit(self):
        permission = Permission.objects.get(
            content_type__app_label="agency", codename="change_agency"
        )
        self.user.user_permissions.add(permission)
        self.client.force_authenticate(user=self.user)
        response = self.client.patch(self.url, {"public_notes": "changed"})
        assert response.status_code == status.HTTP_200_OK
