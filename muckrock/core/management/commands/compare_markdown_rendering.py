# Django
from django.core.management.base import BaseCommand

# Standard Library
import html
import re
from collections import Counter

# MuckRock
from muckrock.core.templatetags.tags import commonmark_filter, markdown_filter
from muckrock.foia.models import FOIANote
from muckrock.project.models import Project
from muckrock.qanda.models import Answer

FIELDS = [
    ("FOIA notes", FOIANote, "note"),
    ("Q&A answers", Answer, "answer"),
    ("Project descriptions", Project, "description"),
]
TAG = re.compile(r"</?([a-z0-9]+)")


def _normalize(rendered):
    return " ".join(html.unescape(rendered).split())


def compare(text):
    """How *text* renders with `commonmark` instead of `markdown`.

    Returns "same", "text" (same tags, different text, such as dashes or quotes)
    or "markup" (different tags, such as a new list or line break).
    """
    old = _normalize(markdown_filter(text))
    new = _normalize(commonmark_filter(text))
    if old == new:
        return "same"
    if TAG.findall(old) == TAG.findall(new):
        return "text"
    return "markup"


class Command(BaseCommand):
    """Report which existing notes, answers and project descriptions render
    differently with the `commonmark` filter than with `markdown`. Read-only."""

    help = "Compare markdown and commonmark rendering of editor-written fields"

    def add_arguments(self, parser):
        parser.add_argument(
            "--examples",
            type=int,
            default=5,
            help="Print this many changed rows per field, with both renderings",
        )

    def handle(self, *args, **options):
        for label, model, field in FIELDS:
            counts = Counter()
            examples = []
            rows = (
                model.objects.exclude(**{field: ""})
                .exclude(**{f"{field}__isnull": True})
                .values_list("pk", field)
                .iterator(chunk_size=500)
            )
            for pk, text in rows:
                result = compare(text)
                counts[result] += 1
                if result == "markup" and len(examples) < options["examples"]:
                    examples.append((pk, text))
            self.stdout.write(
                f"{label}: {sum(counts.values())} rows, {counts['same']} unchanged, "
                f"{counts['text']} text only, {counts['markup']} markup changed"
            )
            for pk, text in examples:
                self.stdout.write(f"\n  {model.__name__} {pk}")
                self.stdout.write(f"  source:     {text!r}")
                self.stdout.write(f"  markdown:   {markdown_filter(text)!r}")
                self.stdout.write(f"  commonmark: {commonmark_filter(text)!r}")
            self.stdout.write("")
