"""
Tests for PDF generation
"""

# Django
from django.core.files.base import ContentFile
from django.test import TestCase

# Standard Library
from io import BytesIO
from unittest.mock import patch

# Third Party
from pypdf import PdfReader, PdfWriter

# MuckRock
from muckrock.communication.models import MailCommunication
from muckrock.foia.factories import FOIACommunicationFactory, FOIAFileFactory
from muckrock.task.factories import SnailMailTaskFactory
from muckrock.task.pdf import LobPDF, SnailMailPDF


class PDFTests(TestCase):
    """Test PDF generation"""

    def test_snail_mail_prepare(self):
        """Generate a SnailMailPDF"""
        snail = SnailMailTaskFactory()
        pdf = SnailMailPDF(
            snail.communication, snail.category, snail.switch, snail.amount
        )
        prepared_pdf, page_count, files, mail = pdf.prepare()
        assert prepared_pdf
        assert page_count == 1
        assert files == []
        assert isinstance(mail, MailCommunication)

    def test_lob_prepare(self):
        """Generate a LobPDF"""
        communication = FOIACommunicationFactory()
        pdf = LobPDF(communication, "n", False, 0)
        prepared_pdf, page_count, files, mail = pdf.prepare()
        assert prepared_pdf
        assert page_count == 1
        assert files == []
        assert isinstance(mail, MailCommunication)

    def test_strips_emoji_from_the_letter(self):
        """Emoji are dropped from the letter and the text around them kept"""
        emoji = "\U0001f389\U0001f44d\U0001f3fd"
        communication = FOIACommunicationFactory(
            communication=f"Thanks for the records {emoji} see you"
        )
        pdf = LobPDF(communication, "n", False, 0)
        prepared_pdf, _, _, _ = pdf.prepare()
        text = PdfReader(prepared_pdf).pages[0].extract_text()
        assert "Thanks for the records" in text
        assert "see you" in text
        assert "\U0001f389" not in text

    def test_truncates_an_over_limit_letter_with_a_matching_page_total(self):
        """A letter over the page limit is cut, and its footer counts the kept pages"""
        communication = FOIACommunicationFactory(
            communication="\n".join(f"Line {i}" for i in range(1200))
        )
        pdf = LobPDF(communication, "n", False, 0)
        prepared_pdf, _, _, _ = pdf.prepare()
        reader = PdfReader(prepared_pdf)
        assert len(reader.pages) == pdf.page_limit
        last_page = reader.pages[-1].extract_text()
        assert last_page.count(f"Page {pdf.page_limit} of {pdf.page_limit}") == 1

    def test_attaches_an_aes_encrypted_pdf_with_no_open_password(self):
        """An AES-encrypted attachment that opens without a password is merged"""
        source = PdfWriter()
        source.add_blank_page(width=612, height=792)
        source.add_blank_page(width=612, height=792)
        source.encrypt(user_password="", owner_password="owner", algorithm="AES-256")
        encrypted = BytesIO()
        source.write(encrypted)

        communication = FOIACommunicationFactory()
        attachment = FOIAFileFactory(
            comm=communication,
            ffile=ContentFile(encrypted.getvalue(), name="encrypted.pdf"),
        )
        pdf = LobPDF(communication, "n", False, 0)
        prepared_pdf, page_count, files, _ = pdf.prepare()

        assert files == [(attachment, "attached", 2)]
        assert page_count == 3
        assert len(PdfReader(prepared_pdf).pages) == 3


def blank_pdf(pages, name="blank.pdf"):
    """A ContentFile holding a Letter-size PDF with the given number of pages"""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    buf = BytesIO()
    writer.write(buf)
    return ContentFile(buf.getvalue(), name=name)


def letter(lines, pages, amount=0):
    """A communication whose LobPDF letter is exactly `pages` long"""
    communication = FOIACommunicationFactory(
        communication="\n".join(f"Line {i}" for i in range(lines))
    )
    probe = LobPDF(communication, "n", False, amount)
    probe.generate()
    assert probe.page == pages, f"expected a {pages}-page letter, got {probe.page}"
    return communication


class MailPageLimitTests(TestCase):
    """Attachments and letter truncation keep mail within the page limit"""

    def test_stops_attaching_when_attachments_together_reach_the_payment_limit(self):
        communication = letter(lines=40, pages=2, amount=25)
        first = FOIAFileFactory(comm=communication, ffile=blank_pdf(4))
        second = FOIAFileFactory(comm=communication, ffile=blank_pdf(4))
        pdf = LobPDF(communication, "n", False, 25)
        assert pdf.page_limit == 6

        prepared_pdf, page_count, files, _ = pdf.prepare()

        assert files == [(first, "attached", 4), (second, "skipped", 4)]
        assert page_count == 6
        assert len(PdfReader(prepared_pdf).pages) == 6

    def test_counts_every_attached_file_in_the_page_total(self):
        communication = letter(lines=80, pages=3)
        first = FOIAFileFactory(comm=communication, ffile=blank_pdf(6))
        second = FOIAFileFactory(comm=communication, ffile=blank_pdf(6))
        pdf = SnailMailPDF(communication, "n", False)

        prepared_pdf, page_count, files, _ = pdf.prepare()

        assert files == [(first, "attached", 6), (second, "skipped", 6)]
        assert page_count == 9
        assert len(PdfReader(prepared_pdf).pages) == 9

    def test_counts_attachments_that_fit_after_a_skipped_one(self):
        communication = letter(lines=80, pages=3)
        first = FOIAFileFactory(comm=communication, ffile=blank_pdf(5))
        second = FOIAFileFactory(comm=communication, ffile=blank_pdf(6))
        third = FOIAFileFactory(comm=communication, ffile=blank_pdf(2))
        pdf = LobPDF(communication, "n", False, 0)

        prepared_pdf, page_count, files, _ = pdf.prepare()

        assert files == [
            (first, "attached", 5),
            (second, "skipped", 6),
            (third, "attached", 2),
        ]
        assert page_count == 10
        assert len(PdfReader(prepared_pdf).pages) == 10

    def test_reports_the_truncated_length_of_an_over_limit_letter(self):
        communication = FOIACommunicationFactory(
            communication="\n".join(f"Line {i}" for i in range(1200))
        )
        pdf = LobPDF(communication, "n", False, 0)

        prepared_pdf, page_count, files, _ = pdf.prepare()

        assert files == []
        assert page_count == 12
        assert len(PdfReader(prepared_pdf).pages) == 12

    def test_skips_an_attachment_on_a_truncated_letter(self):
        communication = FOIACommunicationFactory(
            communication="\n".join(f"Line {i}" for i in range(1200))
        )
        attachment = FOIAFileFactory(comm=communication, ffile=blank_pdf(1))
        pdf = LobPDF(communication, "n", False, 0)

        prepared_pdf, page_count, files, _ = pdf.prepare()

        assert files == [(attachment, "skipped", 1)]
        assert page_count == 12
        assert len(PdfReader(prepared_pdf).pages) == 12

    def test_does_not_convert_an_image_that_will_be_skipped(self):
        communication = FOIACommunicationFactory(
            communication="\n".join(f"Line {i}" for i in range(1200))
        )
        image = FOIAFileFactory(
            comm=communication, ffile=ContentFile(b"not read", name="photo.png")
        )
        pdf = LobPDF(communication, "n", False, 0)

        with patch("muckrock.task.pdf.img2pdf.convert") as convert:
            _, page_count, files, _ = pdf.prepare()

        convert.assert_not_called()
        assert files == [(image, "skipped", 1)]
        assert page_count == 12
