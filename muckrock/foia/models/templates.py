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

# Stand-ins for names a letter preview can't show
PROXY_NAME = "[our volunteer filer]"
YOUR_NAME = "[your name]"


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
        """Handle user names and proxies

        `user_name` and `proxy_name` stand in for the user's and the proxy's
        names when given.
        """
        if kwargs.get("html"):
            tags.extend(make_tags("name"))
            return

        user_name = kwargs.get("user_name") or (
            user.profile.full_name if user.is_authenticated else None
        )
        proxy = kwargs.get("proxy")
        if proxy:
            jurisdiction_name = (
                jurisdiction.legal.name if jurisdiction else "{ jurisdiction }"
            )
            proxy_name = kwargs.get("proxy_name") or proxy.profile.full_name
            coordination_clause = (
                "" if proxy == user else f", in coordination with {user_name}"
            )
            filer = (
                f"{proxy_name}, a citizen of {jurisdiction_name}{coordination_clause}."
            )
            tags.append(("{ name }", filer))
            tags.append(("{ closing }", f"This request is filed by {filer}"))
        elif user_name:
            tags.append(("{ name }", user_name))
            tags.append(("{ closing }", f"Sincerely,\n\n{user_name}"))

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

    def preview_values(self, agency, user, no_proxy=False):
        """What each placeholder becomes in a request to this agency, by tag name

        The proxy filer's name is left out, to keep who our proxies are private,
        and an anonymous user's name is not known yet.
        """
        proxy = None if no_proxy else agency.get_proxy_info().get("from_user")
        tags = self._tags(
            agency,
            user,
            None,
            proxy=proxy,
            proxy_name=None if proxy == user else PROXY_NAME,
            user_name=None if user.is_authenticated else YOUR_NAME,
        )
        return {
            tag[2:-2]: str(value) for tag, value in tags if tag != REQUESTED_DOCS_TAG
        }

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
