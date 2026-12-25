"""
Tests for fine uploader integration
"""

# Django
from django.test import RequestFactory, TestCase
from django.urls import reverse

# Standard Library
import json

# MuckRock
from muckrock.core.factories import UserFactory
from muckrock.fine_uploader import views
from muckrock.foia.factories import (
    FOIACommunicationFactory,
    FOIARequestFactory,
    OutboundRequestAttachmentFactory,
)
from muckrock.foia.models import OutboundRequestAttachment


class TestFineUploaderSuccessView(TestCase):
    """Tests for fine uploader success view"""

    def test_success_success(self):
        """Test a successful post to the success view"""
        foia = FOIARequestFactory()
        key = f"outbound_request_attachments/{foia.user.username}/{foia.pk}/file.pdf"
        request = RequestFactory().post(
            reverse("fine-uploader-success-request"), {"id": foia.pk, "key": key}
        )
        request.user = foia.user
        response = views.success_request(request)
        assert response.status_code == 200
        attachment = OutboundRequestAttachment.objects.get(foia=foia)
        assert attachment.ffile.name == key
        assert attachment.user == foia.user
        assert not attachment.sent

    def test_success_other_path(self):
        """Files outside the user's folder for this request are refused"""
        foia = FOIARequestFactory()
        folder = f"outbound_request_attachments/{foia.user.username}/{foia.pk}"
        for key in ["foia_files/2026/01/01/file.pdf", f"{folder}/../file.pdf"]:
            request = RequestFactory().post(
                reverse("fine-uploader-success-request"), {"id": foia.pk, "key": key}
            )
            request.user = foia.user
            response = views.success_request(request)
            assert response.status_code == 400
        assert not OutboundRequestAttachment.objects.filter(foia=foia).exists()

    def test_success_comm_requires_staff(self):
        """Only staff may attach files directly to a communication"""
        comm = FOIACommunicationFactory()
        request = RequestFactory().post(
            reverse("fine-uploader-success-comm"),
            {"id": comm.pk, "key": "foia_files/2026/01/01/file.pdf"},
        )
        request.user = comm.foia.user
        response = views.success_comm(request)
        assert response.status_code == 403
        assert not comm.files.exists()

    def test_preupload_comm_requires_staff(self):
        """Only staff may start an upload directly to a communication"""
        request = RequestFactory().post(
            reverse("fine-uploader-preupload-comm"), {"name": "file.pdf"}
        )
        request.user = UserFactory()
        response = views.preupload_comm(request)
        assert response.status_code == 403

    def test_success_bad_comm(self):
        """Test a post to the success view with a non-existent foia"""
        request_factory = RequestFactory()
        request = request_factory.post(
            reverse("fine-uploader-success-request"), {"id": 1234, "key": "file_key"}
        )
        request.user = UserFactory()
        response = views.success_request(request)
        assert response.status_code == 400

    def test_success_bad_user(self):
        """Test a post to the success view with a bad user"""
        foia = FOIARequestFactory()
        request_factory = RequestFactory()
        request = request_factory.post(
            reverse("fine-uploader-success-request"), {"id": foia.pk, "key": "file_key"}
        )
        request.user = UserFactory()
        response = views.success_request(request)
        assert response.status_code == 403

    def test_success_bad_data(self):
        """Test a post to the success view with missing data"""
        foia = FOIARequestFactory()
        request_factory = RequestFactory()
        request = request_factory.post(
            reverse("fine-uploader-success-request"), {"id": foia.pk}
        )
        request.user = foia.user
        response = views.success_request(request)
        assert response.status_code == 400


class TestFineUploaderSessionView(TestCase):
    """Tests for fine uploader session view"""

    def test_session_success(self):
        """Test a successful post to the session view"""
        foia = FOIARequestFactory()
        attachments = OutboundRequestAttachmentFactory.create_batch(
            3, foia=foia, user=foia.user, sent=False
        )
        OutboundRequestAttachmentFactory.create_batch(
            3, foia=foia, user=foia.user, sent=True
        )
        OutboundRequestAttachmentFactory.create_batch(3)
        request_factory = RequestFactory()
        request = request_factory.get(
            reverse("fine-uploader-session-request"), {"id": foia.pk}
        )
        request.user = foia.user
        response = views.session_request(request)
        assert response.status_code == 200
        attm_data = json.loads(response.content)
        attm_data.sort(key=lambda f: f["uuid"])
        attachments.sort(key=lambda f: f.pk)
        for attm_datum, attm in zip(attm_data, attachments):
            assert attm_datum["name"] == attm.name()
            assert attm_datum["uuid"] == attm.pk
            assert attm_datum["size"] == attm.ffile.size
            assert attm_datum["s3Key"] == attm.ffile.name

    def test_session_drops_attachment_missing_from_storage(self):
        """An attachment whose upload never reached storage is deleted"""
        foia = FOIARequestFactory()
        kept = OutboundRequestAttachmentFactory(foia=foia, user=foia.user, sent=False)
        missing = OutboundRequestAttachmentFactory(
            foia=foia, user=foia.user, sent=False
        )
        missing.ffile.storage.delete(missing.ffile.name)
        request = RequestFactory().get(
            reverse("fine-uploader-session-request"), {"id": foia.pk}
        )
        request.user = foia.user
        response = views.session_request(request)
        assert response.status_code == 200
        assert [a["uuid"] for a in json.loads(response.content)] == [kept.pk]
        assert not OutboundRequestAttachment.objects.filter(pk=missing.pk).exists()

    def test_session_bad_comm(self):
        """Test a post to the session view with a non-existent foia"""
        request_factory = RequestFactory()
        request = request_factory.get(
            reverse("fine-uploader-session-request"), {"id": 1234}
        )
        request.user = UserFactory()
        response = views.session_request(request)
        assert response.status_code == 400

    def test_session_bad_user(self):
        """Test a post to the session view with a bad user"""
        foia = FOIARequestFactory()
        request_factory = RequestFactory()
        request = request_factory.get(
            reverse("fine-uploader-session-request"),
            {"id": foia.pk, "name": "file_name", "key": "file_key"},
        )
        request.user = UserFactory()
        response = views.session_request(request)
        assert response.status_code == 403


class TestFineUploaderDeleteView(TestCase):
    """Tests for fine uploader delete view"""

    def test_delete_success(self):
        """Test a successful post to the delete view"""
        attm = OutboundRequestAttachmentFactory()

        request_factory = RequestFactory()
        request = request_factory.post(
            reverse("fine-uploader-delete-request", kwargs={"idx": attm.pk})
        )
        request.user = attm.user
        response = views.delete_request(request, attm.pk)
        assert response.status_code == 200
        assert not OutboundRequestAttachment.objects.filter(pk=attm.pk).exists()

    def test_delete_bad_file(self):
        """Test a post to the delete view with a non-existent file"""
        request_factory = RequestFactory()
        request = request_factory.post(
            reverse("fine-uploader-delete-request", kwargs={"idx": 123456})
        )
        request.user = UserFactory()
        response = views.delete_request(request, 123456)
        assert response.status_code == 400

    def test_delete_bad_user(self):
        """Test a post to the delete view with a bad user"""
        attm = OutboundRequestAttachmentFactory()
        request_factory = RequestFactory()
        request = request_factory.post(
            reverse("fine-uploader-delete-request", kwargs={"idx": attm.pk})
        )
        request.user = UserFactory()
        attm.user = request.user
        attm.save()
        response = views.delete_request(request, attm.pk)
        assert response.status_code == 403


class TestFineUploaderSignView(TestCase):
    """Tests for fine uploader delete view"""


class TestFineUploaderKeyView(TestCase):
    """Tests for fine uploader delete view"""


class TestFineUploaderBlankView(TestCase):
    """Tests for fine uploader blank view"""

    def test_blank(self):
        """Test the blank view"""
        request_factory = RequestFactory()
        request = request_factory.get(reverse("fine-uploader-blank"))
        request.user = UserFactory()
        response = views.blank(request)
        assert response.status_code == 200
