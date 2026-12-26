"""Optional delivery of paper letters through MailmanAPI."""

# Django
from celery.exceptions import Retry
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse

# Standard Library
import base64
import hmac
import json
import time
from io import BytesIO
from unittest.mock import Mock, patch

# Third Party
import requests
import requests_mock
from constance.test import override_config
from lob_python.api.letters_api import LettersApi
from pypdf import PdfReader, PdfWriter

# MuckRock
from muckrock.communication.models import Address
from muckrock.core.factories import UserFactory
from muckrock.foia.factories import FOIACommunicationFactory, FOIAFileFactory
from muckrock.foia.tasks import prepare_snail_mail
from muckrock.foia.tests.test_lob import send
from muckrock.task.models import SnailMailTask

URL = "https://mailmanapi.com/v1/mail"
PIECE = {"id": "mp_abcdefghijklmnopqrst", "state": "paid"}


@override_settings(MAILMANAPI_KEY="test", MAILMANAPI_MODE="overflow")
@override_config(AUTO_LOB=True)
class MailmanAPITests(TestCase):
    def setUp(self):
        self.comm = FOIACommunicationFactory(
            category="n",
            communication="Please send the records.",
            foia__agency__name="Records Office",
            foia__address=Address.objects.create(
                street="1 St", suite="A", city="Boston", state="MA", zip_code="02108"
            ),
        )
        self.http = requests_mock.Mocker()
        self.http.start()
        self.addCleanup(self.http.stop)

    def attach(self, pages):
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=612, height=792)
        pdf = BytesIO()
        writer.write(pdf)
        FOIAFileFactory(
            comm=self.comm, ffile=ContentFile(pdf.getvalue(), name="records.pdf")
        )

    @patch.object(LettersApi, "create", autospec=True)
    def test_twelve_pages_still_go_to_lob(self, create):
        self.attach(11)
        create.return_value = Mock(id="ltr_short")
        send(self.comm.pk, {}, None)
        assert self.comm.mails.get().lob_id == "ltr_short"
        assert not self.http.called

    @override_settings(MAILMANAPI_MODE="all")
    @patch.object(LettersApi, "create", autospec=True)
    def test_amount_keeps_a_non_check_letter_on_lob(self, create):
        create.return_value = Mock(id="ltr_payment")
        send(self.comm.pk, {"amount": "1.00"}, None)
        assert self.comm.mails.get().lob_id == "ltr_payment"

    def test_sends_all_attachments_when_the_combined_letter_exceeds_twelve_pages(self):
        self.attach(6)
        self.attach(6)
        self.http.post(URL, status_code=201, json=PIECE)
        send(self.comm.pk, {}, "certified_return_receipt")
        mail = self.comm.mails.get()
        assert mail.mailmanapi_id == PIECE["id"]
        assert not mail.lob_id
        assert not SnailMailTask.objects.exists()
        self.comm.foia.refresh_from_db()
        assert self.comm.foia.status == "ack"
        request = self.http.last_request
        body = request.json()
        assert request.headers["Authorization"] == "Bearer test"
        assert request.headers["Idempotency-Key"] == f"muckrock-{self.comm.pk}"
        assert body["reference"] == f"muckrock-{self.comm.pk}"
        assert body["from"]["organization"] == f"DEPT MR {self.comm.foia_id}"
        assert body["to"]["name"] == "Records Office"
        assert body["to"]["line2"] == "A"
        assert body["service"] == "certified_err"
        assert body["send"] and body["hold_on_warning"]
        assert body["max_total_cents"] == 3000
        assert body["options"]["duplex"]
        pdf = base64.b64decode(body["document"]["pdf_base64"])
        assert pdf == mail.pdf.read()
        assert len(PdfReader(BytesIO(pdf)).pages) == 13

    def test_long_body_keeps_its_last_line(self):
        self.comm.communication = "\n".join(f"Line {i}" for i in range(1200))
        self.comm.save()
        self.http.post(URL, json=PIECE)
        send(self.comm.pk, {}, None)
        assert self.http.last_request.json()["service"] == "first_class"
        pages = PdfReader(self.comm.mails.get().pdf).pages
        assert len(pages) > 12
        assert any("Line 1199" in page.extract_text() for page in pages[12:])

    def test_sends_all_94_pages_at_the_duplex_limit(self):
        self.attach(93)
        self.http.post(URL, json=PIECE)
        send(self.comm.pk, {}, None)
        assert self.comm.mails.get().mailmanapi_id == PIECE["id"]
        assert len(PdfReader(self.comm.mails.get().pdf).pages) == 94

    def test_does_not_send_a_partial_letter_over_94_pages(self):
        self.attach(94)
        send(self.comm.pk, {}, None)
        assert SnailMailTask.objects.get().reason == "page"
        assert not self.http.called

    @override_settings(MAILMANAPI_MODE="all")
    def test_staff_see_the_warning_instead_of_a_sent_letter(self):
        self.attach(15)
        error = {"code": "held_on_warning", "message": "Check the suite."}
        self.http.post(URL, status_code=409, json={"error": error})
        send(self.comm.pk, {}, None)
        task = SnailMailTask.objects.get(communication=self.comm)
        assert task.reason == "mail"
        assert task.error_msg == "held_on_warning: Check the suite."
        assert not self.comm.mails.get().mailmanapi_id
        self.client.force_login(UserFactory(is_staff=True))
        response = self.client.get(reverse("snail-mail-pdf", args=[task.pk]))
        assert len(PdfReader(BytesIO(response.content)).pages) >= 16

    @override_settings(MAILMANAPI_KEY="", MAILMANAPI_MODE="all")
    def test_without_a_key_long_letters_still_need_staff(self):
        self.comm.communication = "Line of text\n" * 1200
        self.comm.save()
        send(self.comm.pk, {}, None)
        assert SnailMailTask.objects.get().reason == "page"
        assert not self.http.called

    @override_settings(MAILMANAPI_MODE="all")
    def test_refusal_includes_the_provider_reason(self):
        self.http.post(URL, status_code=422, json={"error": {"message": "Invalid ZIP"}})
        send(self.comm.pk, {}, None)
        assert "Invalid ZIP" in SnailMailTask.objects.get().error_msg

    @override_settings(MAILMANAPI_MODE="all")
    def test_retry_keeps_the_provider_pdf_and_key_after_a_timeout(self):
        self.http.post(URL, [{"exc": requests.Timeout}, {"json": PIECE}])
        with patch.object(prepare_snail_mail, "retry", side_effect=Retry()) as retry:
            with self.assertRaises(Retry):
                send(self.comm.pk, {}, "certified")
        with override_settings(MAILMANAPI_MODE="overflow"):
            call = retry.call_args.kwargs
            prepare_snail_mail.apply(
                args=call["args"], kwargs=call["kwargs"], retries=1
            )
        first, second = self.http.request_history
        assert first.json()["service"] == "certified"
        assert first.json() == second.json()
        assert first.headers["Idempotency-Key"] == second.headers["Idempotency-Key"]
        assert self.comm.mails.get().mailmanapi_id == PIECE["id"]

    @override_settings(
        MAILMANAPI_MODE="all", MAILMANAPI_WEBHOOK_SECRET="whsec_dGVzdA=="
    )
    def test_signed_tracking_updates_verify_mail_once_until_returned(self):
        self.http.post(URL, json=PIECE)
        send(self.comm.pk, {}, "certified")
        mail = self.comm.mails.get()
        url = reverse("mailmanapi-webhook")
        assert self.client.post(url).status_code == 403
        for event in ("mail.mailed", "mail.mailed", "mail.returned"):
            body = json.dumps(
                {
                    "type": event,
                    "timestamp": "2026-02-10T10:00:00Z",
                    "data": {"id": PIECE["id"], "tracking_number": "940123"},
                }
            )
            timestamp = str(int(time.time()))
            digest = hmac.digest(b"test", f"evt.{timestamp}.{body}".encode(), "sha256")
            response = self.client.post(
                url,
                body,
                content_type="application/json",
                HTTP_WEBHOOK_ID="evt",
                HTTP_WEBHOOK_TIMESTAMP=timestamp,
                HTTP_WEBHOOK_SIGNATURE="v1," + base64.b64encode(digest).decode(),
            )
            assert response.status_code == 200
            assert bool(mail.verified()) == (event == "mail.mailed")
        mail.refresh_from_db()
        assert mail.tracking_number == "940123"
        assert mail.events.count() == 2
