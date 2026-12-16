"""Tests for the commonmark filter and the rendering comparison command"""

# Django
from django.core.management import call_command
from django.template.loader import render_to_string

# Standard Library
from io import StringIO

# Third Party
import pytest

# MuckRock
from muckrock.core.factories import AnswerFactory, ProjectFactory
from muckrock.core.management.commands.compare_markdown_rendering import compare
from muckrock.core.templatetags.tags import commonmark_filter
from muckrock.foia.factories import FOIARequestFactory
from muckrock.foia.models import FOIANote


def html(text):
    return " ".join(commonmark_filter(text).split())


def test_renders_a_list_that_starts_right_after_a_paragraph():
    assert html("Records:\n- Contracts\n- Invoices") == (
        "<p>Records:</p> <ul> <li>Contracts</li> <li>Invoices</li> </ul>"
    )


def test_nests_a_list_indented_two_spaces():
    assert html("- Emails\n  - Sent") == (
        "<ul> <li>Emails <ul> <li>Sent</li> </ul> </li> </ul>"
    )


def test_keeps_the_item_after_a_two_paragraph_list_item():
    assert html("- a\n\n    more about a\n- b").count("<li>") == 2


def test_keeps_single_line_breaks():
    assert html("Line one\nLine two") == "<p>Line one<br> Line two</p>"


def test_links_urls_www_addresses_and_emails():
    rendered = html("https://foia.gov/a_b www.muckrock.com info@muckrock.com")
    assert '<a href="https://foia.gov/a_b">' in rendered
    assert '<a href="http://www.muckrock.com">' in rendered
    assert '<a href="mailto:info@muckrock.com">' in rendered


def test_leaves_legal_citations_alone():
    assert html("Exempt under 552(b)(c) -- see (r)") == (
        "<p>Exempt under 552(b)(c) -- see (r)</p>"
    )


def test_curls_quotes():
    assert html('She said "no"') == "<p>She said \u201cno\u201d</p>"


def test_strips_scripts_and_event_handlers():
    rendered = html('<script>alert(1)</script><a href="#" onclick="x()">link</a>')
    assert "script" not in rendered
    assert "onclick" not in rendered


@pytest.mark.django_db
def test_note_template_renders_a_list_right_after_a_paragraph():
    note = FOIANote.objects.create(
        foia=FOIARequestFactory(), note="Still waiting on:\n- Contracts"
    )
    rendered = render_to_string("foia/note.html", {"note": note})
    assert "<ul>" in rendered


@pytest.mark.parametrize(
    "text, result",
    [
        ("Plain text", "same"),
        ("Fees -- waived", "text"),
        ("Records:\n- Contracts", "markup"),
    ],
)
def test_compare_classifies_how_rendering_changes(text, result):
    assert compare(text) == result


@pytest.mark.django_db
def test_compare_command_counts_changes_per_field():
    FOIANote.objects.create(foia=FOIARequestFactory(), note="Records:\n- Contracts")
    FOIANote.objects.create(foia=FOIARequestFactory(), note="Plain text")
    AnswerFactory(answer="Fees -- waived")
    ProjectFactory(description="")
    out = StringIO()
    call_command("compare_markdown_rendering", stdout=out)
    report = out.getvalue()
    assert "FOIA notes: 2 rows, 1 unchanged, 0 text only, 1 markup changed" in report
    assert "Q&A answers: 1 rows, 0 unchanged, 1 text only, 0 markup changed" in report
    assert "Project descriptions: 0 rows" in report
    assert "FOIANote" in report
