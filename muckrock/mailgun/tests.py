"""
Tests for mailgun
"""

# Django
from django.conf import settings
from django.core import mail
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

# Standard Library
import hashlib
import hmac
import itertools
import os
import time
from datetime import date, datetime
from io import StringIO
from unittest.mock import Mock, patch

# Third Party
import boto3
import pytz
import requests
import requests_mock
from botocore.exceptions import ClientError
from freezegun import freeze_time
from moto import mock_aws

# MuckRock
from muckrock.communication.models import EmailAddress, EmailError, EmailOpen
from muckrock.core.test_utils import RunCommitHooksMixin
from muckrock.foia.factories import FOIACommunicationFactory, FOIARequestFactory
from muckrock.foia.models import FOIACommunication
from muckrock.mailgun.utils import download_links
from muckrock.mailgun.views import (
    _html_to_text,
    _looks_like_html,
    bounces,
    delivered,
    opened,
    route_mailgun,
)
from muckrock.task.models import OrphanTask


# pylint:disable=too-many-positional-arguments
class TestMailgunViews(TestCase):
    """Shared methods for testing mailgun views"""

    def sign(self, data):
        """Add mailgun signature to data"""
        token = "token"
        timestamp = int(time.time())
        signature = hmac.new(
            key=settings.MAILGUN_ACCESS_KEY.encode("utf8"),
            msg="{}{}".format(timestamp, token).encode("utf8"),
            digestmod=hashlib.sha256,
        ).hexdigest()
        data["token"] = token
        data["timestamp"] = timestamp
        data["signature"] = signature

    def mailgun_route(
        self,
        from_="from@agency.gov",
        to_="example@requests.muckrock.com",
        subject="Test Subject",
        text="Test Text",
        signature="-John Doe",
        body=None,
        attachments=None,
        sign=True,
        reply_to=None,
    ):
        """Helper function for testing the mailgun route"""
        # pylint: disable=too-many-arguments
        if attachments is None:
            attachments = []
        data = {
            "From": from_,
            "To": to_,
            "subject": subject,
            "stripped-text": text,
            "stripped-signature": signature,
            "body-plain": body or "%s\n%s" % (text, signature),
            "Message-ID": "message_id",
        }
        if reply_to is not None:
            data["Reply-To"] = reply_to
        for i, attachment in enumerate(attachments):
            data["attachment-%d" % (i + 1)] = attachment
        if sign:
            self.sign(data)
        request = self.factory.post(reverse("mailgun-route"), data)
        return route_mailgun(request)


class TestMailgunViewHandleRequest(RunCommitHooksMixin, TestMailgunViews):
    """Tests for _handle_request"""

    def setUp(self):
        """Set up tests"""
        self.factory = RequestFactory()
        mail.outbox = []

    # patching asyncio.run to not run the classification on actual LLM
    @mock_aws
    @patch("asyncio.run", Mock())
    @requests_mock.Mocker()
    def test_normal(self, mock_requests):
        """Test a normal succesful response"""

        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=settings.AWS_STORAGE_BUCKET_NAME)

        url = "https://www.example.com/raw_email/"
        mock_requests.get(
            settings.MAILGUN_API_URL + "/events",
            json={"items": [{"storage": {"url": url}}]},
        )
        mock_requests.get(url, json={"body-mime": "Raw email"})

        foia = FOIARequestFactory(status="ack")
        from_name = "Smith, Bob"
        from_email = "test@agency.gov"
        from_ = '"%s" <%s>' % (from_name, from_email)
        to_ = '%s, "Doe, John" <other@agency.gov>' % foia.get_request_email()
        subject = "Test subject"
        text = "Test normal."
        signature = "-Charlie Jones"

        self.mailgun_route(from_, to_, subject, text, signature)
        foia.refresh_from_db()

        last_comm = foia.communications.last()
        assert last_comm.communication == "%s\n%s" % (text, signature)
        assert last_comm.subject == subject
        assert last_comm.from_user == foia.agency.get_user()
        assert last_comm.to_user == foia.user
        assert last_comm.response
        assert not last_comm.full_html
        self.run_commit_hooks()
        assert last_comm.get_raw_email().raw_email == "Raw email"
        assert last_comm.responsetask_set.count() == 1
        assert foia.email == EmailAddress.objects.fetch(from_email)
        assert set(foia.cc_emails.all()) == set(
            EmailAddress.objects.fetch_many("other@agency.gov")
        )
        assert foia.status == "processed"

    # patching asyncio.run to not run the classification on actual LLM
    @patch("asyncio.run", Mock())
    @requests_mock.Mocker()
    def test_reply_to(self, mock_requests):
        """Test a succesful response with a reply-to header"""
        url = "https://www.example.com/raw_email/"
        mock_requests.get(
            settings.MAILGUN_API_URL + "/events",
            json={"items": [{"storage": {"url": url}}]},
        )
        mock_requests.get(url, json={"body-mime": "Raw email"})

        foia = FOIARequestFactory(status="ack")
        from_name = "Smith, Bob"
        from_email = "test@agency.gov"
        from_ = '"%s" <%s>' % (from_name, from_email)
        reply_to = "reply-to@agency.gov"
        to_ = '%s, "Doe, John" <other@agency.gov>' % foia.get_request_email()
        subject = "Test subject"
        text = "Test normal."
        signature = "-Charlie Jones"

        self.mailgun_route(from_, to_, subject, text, signature, reply_to=reply_to)
        foia.refresh_from_db()

        assert foia.email == EmailAddress.objects.fetch(reply_to)

    # patching asyncio.run to not run the classification on actual LLM
    @patch("asyncio.run", Mock())
    @requests_mock.Mocker()
    def test_noreply(self, mock_requests):
        """Test a succesful response with a no-reply email address"""
        url = "https://www.example.com/raw_email/"
        mock_requests.get(
            settings.MAILGUN_API_URL + "/events",
            json={"items": [{"storage": {"url": url}}]},
        )
        mock_requests.get(url, json={"body-mime": "Raw email"})

        foia = FOIARequestFactory(status="ack")
        original_email = foia.email
        from_name = "No Reply"
        from_email = "no-reply@agency.gov"
        from_ = '"%s" <%s>' % (from_name, from_email)
        to_ = '%s, "Doe, John" <other@agency.gov>' % foia.get_request_email()
        subject = "Test subject"
        text = "Test normal."
        signature = "-Charlie Jones"

        self.mailgun_route(from_, to_, subject, text, signature)
        foia.refresh_from_db()

        assert foia.email == original_email

    # patching asyncio.run to not run the classification on actual LLM
    @patch("asyncio.run", Mock())
    @requests_mock.Mocker()
    def test_no_reply_flag(self, mock_requests):
        """Test that an address flagged no_reply is not routed to,
        even when its local part doesn't look like a no-reply address"""
        url = "https://www.example.com/raw_email/"
        mock_requests.get(
            settings.MAILGUN_API_URL + "/events",
            json={"items": [{"storage": {"url": url}}]},
        )
        mock_requests.get(url, json={"body-mime": "Raw email"})

        foia = FOIARequestFactory(status="ack")
        original_email = foia.email

        # a normal-looking address that would pass the string heuristic
        from_name = "Yes reply"
        from_email = "yesreply@agency.gov"  # actually a noreply address
        from_ = '"%s" <%s>' % (from_name, from_email)

        # flag it as no_reply before routing
        email_address = EmailAddress.objects.fetch(from_email)
        email_address.no_reply = True
        email_address.save()

        to_ = '%s, "Doe, John" <other@agency.gov>' % foia.get_request_email()
        subject = "Test subject"
        text = "Test normal."
        signature = "-Charlie Jones"

        self.mailgun_route(from_, to_, subject, text, signature)
        foia.refresh_from_db()
        # Confirm that the contact email for this request is left untouched
        # If the email from the agency is marked as a no reply manually
        assert foia.email == original_email

    def test_bad_sender(self):
        """Test receiving a message from an unauthorized sender"""

        foia = FOIARequestFactory()
        from_ = "test@agency.com"
        to_ = foia.get_request_email()
        text = "Test bad sender."
        signature = "-Spammer"
        self.mailgun_route(from_, to_, text=text, signature=signature)

        communication = FOIACommunication.objects.get(likely_foia=foia)
        assert communication.communication == "%s\n%s" % (text, signature)
        assert OrphanTask.objects.filter(
            communication=communication,
            reason="bs",
            address=foia.get_request_email().split("@")[0],
        ).exists()

    def test_block_incoming(self):
        """Test receiving a message from an unauthorized sender"""

        foia = FOIARequestFactory(block_incoming=True)
        to_ = foia.get_request_email()
        text = "Test block incoming."
        signature = "-Too Late"
        self.mailgun_route(to_=to_, text=text, signature=signature)

        communication = FOIACommunication.objects.get(likely_foia=foia)
        assert communication.communication == "%s\n%s" % (text, signature)
        assert OrphanTask.objects.filter(
            communication=communication,
            reason="ib",
            address=foia.get_request_email().split("@")[0],
        ).exists()

    def test_bad_addr(self):
        """Test sending to a non existent FOIA request"""

        to_ = "123-12345678@requests.muckrock.com"
        text = "Test bad address."
        self.mailgun_route(to_=to_, text=text)

        assert OrphanTask.objects.filter(reason="ia", address="123-12345678").exists()

    def test_attachments(self):
        """Test a message with an attachment"""
        try:
            foia = FOIARequestFactory()
            to_ = foia.get_request_email()
            attachments = [StringIO("Good file"), StringIO("Ignore File")]
            attachments[0].name = "data.pdf"
            attachments[1].name = "ignore.p7s"
            self.mailgun_route(to_=to_, attachments=attachments)
            foia.refresh_from_db()
            file_path = date.today().strftime("foia_files/%Y/%m/%d/data.pdf")
            assert foia.get_files().count() == 1
            assert foia.get_files().first().ffile.name == file_path
        finally:
            foia.communications.first().files.first().delete()
            file_path = os.path.join(settings.SITE_ROOT, "static/media/", file_path)
            if os.path.exists(file_path):
                os.remove(file_path)

    def test_bad_strip(self):
        """Test an improperly stripped message"""

        foia = FOIARequestFactory()
        to_ = foia.get_request_email()
        text = ""
        body = "Here is the full body."
        self.mailgun_route(to_=to_, text=text, body=body)

        last_comm = foia.communications.last()
        assert last_comm.communication == body

    def test_bad_verify(self):
        """Test an improperly signed message"""

        foia = FOIARequestFactory(block_incoming=True)
        to_ = foia.get_request_email()
        response = self.mailgun_route(to_=to_, sign=False)
        assert response.status_code == 403

    @override_settings(DATA_UPLOAD_MAX_NUMBER_FILES=1)
    @patch("muckrock.mailgun.views.sentry_sdk.capture_exception")
    def test_too_many_files(self, mock_capture):
        """Too many attachments returns 406 and reports to Sentry"""
        foia = FOIARequestFactory()
        to_ = foia.get_request_email()
        attachments = [StringIO("File one"), StringIO("File two")]
        attachments[0].name = "one.pdf"
        attachments[1].name = "two.pdf"
        response = self.mailgun_route(to_=to_, attachments=attachments)

        assert response.status_code == 406
        mock_capture.assert_called_once()
        assert foia.communications.count() == 0

    def test_deleted(self):
        """Test a message to a deleted request"""

        foia = FOIARequestFactory(status="abandoned", deleted=True)
        from_name = "Smith, Bob"
        from_email = "test@agency.gov"
        from_ = '"%s" <%s>' % (from_name, from_email)
        to_ = foia.get_request_email()
        subject = "Test subject"
        text = "Test normal."
        signature = "-Charlie Jones"

        self.mailgun_route(from_, to_, subject, text, signature)
        foia.refresh_from_db()

        # no communication should be created, and an autoreply sould be mailed out
        assert foia.communications.count() == 0
        assert mail.outbox[0].body == render_to_string(
            "text/foia/deleted_autoreply.txt"
        )
        assert mail.outbox[0].to == [from_]


class TestMailgunViewCatchAll(TestMailgunViews):
    """Tests for catch all"""

    def setUp(self):
        """Set up tests"""
        self.factory = RequestFactory()

    def test_catchall(self):
        """Test catching an orphan"""

        to_ = "foobar@requests.muckrock.com"
        text = "Test catch all orphan."
        signature = "-Clumsy Typer"

        self.mailgun_route(to_=to_, text=text, signature=signature)

        task = OrphanTask.objects.get(
            reason="ia", address="foobar@requests.muckrock.com"
        )
        assert task.communication.communication == "%s\n%s" % (text, signature)


@freeze_time("2017-01-02 12:00:00 EST", tz_offset=-5)
class TestMailgunViewWebHooks(TestMailgunViews):
    """Tests for mailgun webhooks"""

    def setUp(self):
        """Set up tests"""
        self.factory = RequestFactory()

    def test_bounce(self):
        """Test a bounce webhook"""

        recipient = "alice@example.com"
        comm = FOIACommunicationFactory(
            foia__email=EmailAddress.objects.fetch(recipient), foia__agency__fax=None
        )
        email = comm.emails.first()
        event = "failed"
        severity = "permanent"
        code = 550
        error = (
            "5.1.1 The email account that you tried to reach "
            "does not exist. Please try 5.1.1 double-checking "
            "the recipient's email address for typos or 5.1.1 "
            "unnecessary spaces. Learn more at 5.1.1 "
            "http://support.example.com/mail/bin/answer.py"
        )
        signature = {}
        self.sign(signature)
        data = {
            "event-data": {
                "event": event,
                "timestamp": int(time.time()),
                "severity": severity,
                "recipient": recipient,
                "delivery-status": {
                    "code": code,
                    "description": error,
                },
                "user-variables": {
                    "email_id": email.pk,
                },
            },
            "signature": signature,
        }
        request = self.factory.post(
            reverse("mailgun-bounces"), data, content_type="application/json"
        )
        bounces(request)  # pylint: disable=no-value-for-parameter
        comm.refresh_from_db()

        assert EmailError.objects.filter(
            email=email,
            datetime=datetime(2017, 1, 2, 17, tzinfo=pytz.utc),
            recipient=EmailAddress.objects.fetch(recipient),
            code=code,
            error=error,
            event=severity,
        ).exists()

    def test_open(self):
        """Test an open webhook"""
        # pylint: disable=too-many-locals

        recipient = "alice@example.com"
        comm = FOIACommunicationFactory(
            foia__email=EmailAddress.objects.fetch(recipient)
        )
        email = comm.emails.first()
        event = "opened"
        city = "Boston"
        region = "MA"
        country = "US"
        client_type = "browser"
        client_name = "Chrome"
        client_os = "Linux"
        device_type = "desktop"
        user_agent = (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.31 "
            "(KHTML, like Gecko) Chrome/26.0.1410.43 Safari/537.31"
        )
        ip_address = "50.56.129.169"
        signature = {}
        self.sign(signature)
        data = {
            "event-data": {
                "event": event,
                "timestamp": int(time.time()),
                "ip": ip_address,
                "user-variables": {
                    "email_id": email.pk,
                },
                "recipient": recipient,
                "geolocation": {
                    "city": city,
                    "region": region,
                    "country": country,
                },
                "client-info": {
                    "client-type": client_type,
                    "client-name": client_name,
                    "client-os": client_os,
                    "device-type": device_type,
                    "user-agent": user_agent,
                },
            },
            "signature": signature,
        }
        request = self.factory.post(
            reverse("mailgun-opened"), data, content_type="application/json"
        )
        opened(request)  # pylint: disable=no-value-for-parameter
        comm.refresh_from_db()

        assert EmailOpen.objects.filter(
            email=email,
            datetime=datetime(2017, 1, 2, 17, tzinfo=pytz.utc),
            recipient=EmailAddress.objects.fetch(recipient),
            city=city,
            region=region,
            country=country,
            client_type=client_type,
            client_name=client_name,
            client_os=client_os,
            device_type=device_type,
            user_agent=user_agent[:255],
            ip_address=ip_address,
        ).exists()

    def test_delivered(self):
        """Test a delivered webhook"""

        comm = FOIACommunicationFactory()
        email = comm.emails.first()
        signature = {}
        self.sign(signature)
        data = {
            "event-data": {
                "event": "delivered",
                "timestamp": int(time.time()),
                "user-variables": {"email_id": email.pk},
            },
            "signature": signature,
        }
        request = self.factory.post(
            reverse("mailgun-delivered"), data, content_type="application/json"
        )
        delivered(request)  # pylint: disable=no-value-for-parameter
        comm.refresh_from_db()

        assert comm.emails.first().confirmed_datetime == datetime(
            2017, 1, 2, 17, tzinfo=pytz.utc
        )


class TestMailgunHtmlBody(TestCase):
    """Tests for detecting and converting HTML sent in a text/plain part
    (as Granicus/GovQA does)"""

    # This is a trimmed down and anonymized real govqa comm body.
    # HTML in what should be plain text
    # with a link and a tracking image
    GOVQA_BODY = (
        '<br><br><div style="text-align: center;">'
        '<img alt="" src="https://track.example/logo.png" width="100%" /></div>\r\n'
        "<div>\r\n"
        "<div>Dear s,</div>\r\n"
        "<div>&nbsp;</div>\r\n"
        "<div>Thank you for registering with the Records Center.</div>\r\n"
        "<div>&nbsp;</div>\r\n"
        '<div>Reset here: <a title="Reset" '
        'href="https://portal.example/reset?tok=abc" target="_blank">'
        "Request Temporary Password</a></div>\r\n"
        "</div>"
    )

    def test_looks_like_html_detects_leading_tag(self):
        """Bodies that open with an HTML tag are detected"""
        assert _looks_like_html(self.GOVQA_BODY)
        assert _looks_like_html("<div>hello</div>")
        # Case with a leading whitespace
        assert _looks_like_html("  \r\n<br><br><div>x</div>")

    def test_html_to_text_strips_tags_and_keeps_content(self):
        """Conversion removes markup but preserves the readable text"""
        result = _html_to_text(self.GOVQA_BODY)
        assert "<div" not in result
        assert "<img" not in result
        assert "&nbsp;" not in result
        assert "Dear s," in result
        assert "Thank you for registering with the Records Center." in result

    def test_html_to_text_preserves_links(self):
        """Anchor hrefs are inlined as text so the URL isn't lost"""
        result = _html_to_text(self.GOVQA_BODY)
        assert "Request Temporary Password" in result
        assert "https://portal.example/reset?tok=abc" in result

    def test_html_to_text_trims_malformed_href(self):
        """A missing closing quote must not drag ` target=` into the href"""
        body = (
            '<div><a href="https://portal.example/x=1 target="_blank">'
            "click</a></div>"
        )
        result = _html_to_text(body)
        assert "https://portal.example/x=1" in result
        assert "target=" not in result

    def test_html_to_text_returns_body_on_conversion_failure(self):
        """If parsing/conversion raises, the original body is returned unchanged
        rather than propagating the error into email ingest"""
        body = "<div>some content</div>"
        with patch(
            "muckrock.mailgun.views.BeautifulSoup", side_effect=Exception("boom")
        ):
            assert _html_to_text(body) == body


@override_settings(MAX_LINK_DOWNLOAD_SIZE=100, CELERY_TASK_TIME_LIMIT=300)
class TestDownloadLinks(TestCase):
    """Tests for downloading linked files from incoming mail, all or nothing"""

    LINK = "https://www.dropbox.com/scl/fo/abc/def?rlkey=xyz&dl=0"
    DOWNLOAD = "https://www.dropbox.com/scl/fo/abc/def?rlkey=xyz&dl=1"
    LINK_2 = "https://www.dropbox.com/scl/fo/ghi/jkl?rlkey=xyz&dl=0"
    DOWNLOAD_2 = "https://www.dropbox.com/scl/fo/ghi/jkl?rlkey=xyz&dl=1"

    def setUp(self):
        aws = mock_aws()
        aws.start()
        self.addCleanup(aws.stop)
        self.s3 = boto3.client("s3")
        self.s3.create_bucket(Bucket=settings.AWS_MEDIA_BUCKET_NAME)
        self.storage = patch("muckrock.mailgun.utils.default_storage").start()
        self.addCleanup(patch.stopall)

    @property
    def uploads(self):
        """Bodies of the objects in the media bucket, by key"""
        bucket = settings.AWS_MEDIA_BUCKET_NAME
        listing = self.s3.list_objects_v2(Bucket=bucket).get("Contents", [])
        return {
            obj["Key"]: self.s3.get_object(Bucket=bucket, Key=obj["Key"])["Body"].read()
            for obj in listing
        }

    def make_comm(self, text=None):
        """Mock communication with the given text"""
        return Mock(pk=1, communication=text or f"Records here: {self.LINK}")

    def test_downloads_and_attaches(self):
        """A file under the cap is streamed to S3 and attached by path"""
        comm = self.make_comm()
        with requests_mock.Mocker() as mock_requests:
            mock_requests.get(
                self.DOWNLOAD,
                content=b"zip bytes",
                headers={"Content-Disposition": 'attachment; filename="records.zip"'},
            )
            download_links(comm)
        assert list(self.uploads.values()) == [b"zip bytes"]
        comm.attach_file.assert_called_once()
        assert comm.attach_file.call_args.kwargs["name"] == "records.zip"

    def test_uploads_are_public(self):
        """A downloaded file is public, so the request page can link to it"""
        comm = self.make_comm()
        with requests_mock.Mocker() as mock_requests:
            mock_requests.get(self.DOWNLOAD, content=b"zip bytes")
            download_links(comm)
        (key,) = self.uploads
        acl = self.s3.get_object_acl(Bucket=settings.AWS_MEDIA_BUCKET_NAME, Key=key)
        assert {
            "Grantee": {
                "Type": "Group",
                "URI": "http://acs.amazonaws.com/groups/global/AllUsers",
            },
            "Permission": "READ",
        } in acl["Grants"]

    def test_content_length_over_cap(self):
        """A Content-Length over the cap is skipped before reading the body"""
        comm = self.make_comm()
        with requests_mock.Mocker() as mock_requests:
            mock_requests.get(
                self.DOWNLOAD, content=b"x" * 10, headers={"Content-Length": "1000"}
            )
            download_links(comm)
        assert not self.uploads
        comm.attach_file.assert_not_called()

    def test_stream_over_cap(self):
        """A body over the cap with no Content-Length is aborted mid-stream"""
        comm = self.make_comm()
        with requests_mock.Mocker() as mock_requests:
            mock_requests.get(self.DOWNLOAD, content=b"x" * 200)
            download_links(comm)
        assert not self.uploads
        comm.attach_file.assert_not_called()

    def test_deadline_exceeded(self):
        """A download running past the deadline is aborted mid-stream"""
        comm = self.make_comm()
        with requests_mock.Mocker() as mock_requests, patch(
            "muckrock.mailgun.utils.time.monotonic", side_effect=itertools.count(0, 500)
        ):
            mock_requests.get(self.DOWNLOAD, content=b"abc")
            download_links(comm)
        assert not self.uploads
        comm.attach_file.assert_not_called()

    def test_http_error(self):
        """An HTTP error attaches nothing instead of the error page"""
        comm = self.make_comm()
        with requests_mock.Mocker() as mock_requests:
            mock_requests.get(self.DOWNLOAD, status_code=404, content=b"Not Found")
            download_links(comm)
        comm.attach_file.assert_not_called()

    def test_connection_error(self):
        """A connection error attaches nothing instead of crashing"""
        comm = self.make_comm()
        with requests_mock.Mocker() as mock_requests:
            mock_requests.get(self.DOWNLOAD, exc=requests.exceptions.ConnectionError)
            download_links(comm)
        comm.attach_file.assert_not_called()

    def test_storage_error(self):
        """An S3 error attaches nothing instead of crashing"""
        comm = self.make_comm()
        error = ClientError({"Error": {"Code": "AccessDenied"}}, "UploadPart")
        with requests_mock.Mocker() as mock_requests, patch(
            "muckrock.mailgun.utils.smart_open.open", side_effect=error
        ):
            mock_requests.get(self.DOWNLOAD, content=b"abc")
            download_links(comm)
        comm.attach_file.assert_not_called()

    def test_partial_failure_attaches_nothing(self):
        """If any link fails, nothing is attached and earlier uploads are deleted"""
        comm = self.make_comm(text=f"Part one: {self.LINK} Part two: {self.LINK_2}")
        with requests_mock.Mocker() as mock_requests:
            mock_requests.get(self.DOWNLOAD, content=b"first")
            mock_requests.get(self.DOWNLOAD_2, status_code=404)
            download_links(comm)
        comm.attach_file.assert_not_called()
        assert len(self.uploads) == 1
        self.storage.delete.assert_called_once()

    def test_no_links(self):
        """A communication with no Dropbox links makes no requests"""
        comm = self.make_comm(text="No links here")
        with requests_mock.Mocker():
            download_links(comm)
        comm.attach_file.assert_not_called()
