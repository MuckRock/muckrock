"""
FOIATemplate allows users to create their own request template language

These can be shared among organizations or specified as the defaults
for certain jurisdictions or agencies
"""

# Django
from django.contrib.auth.models import User
from django.db import models

# MuckRock
from muckrock.foia.querysets import FOIATemplateQuerySet

# Placeholders a template may use, other than { requested docs }, and what
# each is replaced with
TEMPLATE_TAGS = {
    "law name": "This will be replaced by the relevant transparency law",
    "short name": "This will be replaced by the abbreviation for the "
    "relevant transparency law",
    "days": "Number of days statute requires or default of 10 days if no "
    "requirement",
    "agency name": "This will be replaced by the name of the agency",
    "waiver": "This will be replaced by jurisdiction appropriate fee waiver language "
    "if available, or generic fee waiver language otherwise",
    "name": "This will be replaced by your full name, or the name of "
    "the proxy filer if required",
    "closing": "This will be replaced by a closing with your full name, or the "
    "name of the proxy filer if required",
}

REQUESTED_DOCS_TAG = "{ requested docs }"


def make_tag(tag, title):
    """Make a tooltip tag for an html template placeholder"""
    return (tag, f'<abbr class="tooltip" title="{title}">{tag}</abbr>')


def make_tags(*names):
    """Make tooltip tags for the named html template placeholders"""
    return [make_tag(f"{{ {name} }}", TEMPLATE_TAGS[name]) for name in names]


class FOIATemplate(models.Model):
    """A custom template for public records request language"""

    name = models.CharField(max_length=255, unique=True)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="templates")
    jurisdiction = models.ForeignKey(
        "jurisdiction.Jurisdiction",
        related_name="templates",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
    )
    template = models.TextField()

    objects = FOIATemplateQuerySet.as_manager()

    class Meta:
        verbose_name = "FOIA Template"

    def __str__(self):
        return self.name

    def _handle_users(self, tags, user, jurisdiction, **kwargs):
        """Handle user names and proxies"""
        proxy = kwargs.get("proxy")
        if proxy:
            jurisdiction_name = (
                jurisdiction.legal.name if jurisdiction else "{ jurisdiction }"
            )
            coordination_clause = (
                ""
                if proxy == user
                else f", in coordination with {user.profile.full_name}"
            )

        if kwargs.get("html"):
            tags.extend(make_tags("name"))
        elif proxy:
            tags.append(
                (
                    "{ name }",
                    f"{proxy.profile.full_name}, a citizen of "
                    f"{jurisdiction_name}{coordination_clause}.",
                )
            )
        elif user.is_authenticated:
            tags.append(("{ name }", user.profile.full_name))

        if kwargs.get("html"):
            pass
        elif proxy:
            tags.append(
                (
                    "{ closing }",
                    f"This request is filed by {proxy.profile.full_name}, a citizen of "
                    f"{jurisdiction_name}{coordination_clause}.",
                )
            )
        elif user.is_authenticated:
            tags.append(("{ closing }", f"Sincerely,\n\n{user.profile.full_name}"))

    def _tags(self, agency, user, requested_docs, **kwargs):
        """Each placeholder and its replacement for a given agency, in order"""
        jurisdiction = kwargs.pop(
            "jurisdiction", agency.jurisdiction if agency else None
        )
        tags = [
            ("{ law name }", jurisdiction.get_law_name()),
            ("{ short name }", jurisdiction.get_law_name(abbrev=True)),
            ("{ days }", jurisdiction.get_days()),
            ("{ waiver }", jurisdiction.get_waiver()),
            (REQUESTED_DOCS_TAG, requested_docs),
        ]
        if agency:
            tags.append(("{ agency name }", agency.name))

        self._handle_users(tags, user, jurisdiction, **kwargs)
        return tags

    def render(self, agency, user, requested_docs, **kwargs):
        """Render this template for a given agency"""
        template = self.template
        for tag, replace in self._tags(agency, user, requested_docs, **kwargs):
            template = template.replace(tag, str(replace))
        return template

    def preview_values(self, agency, user):
        """What each placeholder becomes in a request to this agency, by tag name

        Leaves out the requester's name where a proxy may file the request,
        since who that is isn't known until it's filed.
        """
        values = {
            tag[2:-2]: str(value)
            for tag, value in self._tags(agency, user, None)
            if tag != REQUESTED_DOCS_TAG
        }
        if agency.get_proxy_info()["proxy"]:
            values.pop("name", None)
            values.pop("closing", None)
        return values

    def split(self):
        """The text before and after { requested docs }, or None if it's missing

        Line endings are normalized to newlines.
        """
        parts = self.template.replace("\r\n", "\n").split(REQUESTED_DOCS_TAG)
        if len(parts) != 2:
            return None
        return parts[0].strip(), parts[1].strip()

    def render_generic(self, user, requested_docs, **kwargs):
        """Render this template in a generic manner"""
        if not kwargs.get("html"):
            return self.template

        template = self.template

        tags = [
            *make_tags("law name", "short name", "days", "agency name", "waiver"),
            (REQUESTED_DOCS_TAG, requested_docs),
        ]

        self._handle_users(tags, user, None, **kwargs)

        for tag, replace in tags:
            template = template.replace(tag, str(replace))
        return template
