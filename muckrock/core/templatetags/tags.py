"""
General temaplate tags
"""

# Django
from django import template
from django.conf import settings
from django.core.cache import InvalidCacheBackendError, caches
from django.core.cache.utils import make_template_fragment_key
from django.template import Library, Node, TemplateSyntaxError, VariableDoesNotExist
from django.template.defaultfilters import stringfilter
from django.utils.html import format_html
from django.utils.safestring import mark_safe

# Standard Library
import re
import zlib
from email.parser import Parser

# Third Party
import markdown
import smartypants as _smartypants
from constance import config
from markdown_it import MarkdownIt
from sorl.thumbnail.templatetags.thumbnail import thumbnail

# MuckRock
from muckrock.core.forms import NewsletterSignupForm, TagManagerForm
from muckrock.core.sanitize import ALLOWED_ATTRIBUTES, ALLOWED_TAGS, clean_html
from muckrock.foia.models import FOIARequest
from muckrock.project.forms import ProjectManagerForm

register = Library()


# pylint:disable=too-many-positional-arguments
@register.simple_tag
def autologin(url, user):
    """Generate an autologin url for the user."""
    if not user or not user.is_authenticated:
        return "{}/{}".format(settings.MUCKROCK_URL, url)

    return user.profile.wrap_url(url)


@register.simple_tag
def active(request, pattern):
    """Check url against pattern to determine active css attribute"""
    pattern = pattern.replace("{{user}}", str(request.user))
    if re.search(pattern, request.path):
        return "current-tab"
    return ""


@register.simple_tag
def page_link(request, page_num):
    """Generates a pagination link that preserves context"""
    query = request.GET.copy()
    query["page"] = page_num
    return "?" + query.urlencode()


@register.simple_tag
def obj_link(obj):
    """Generate a link if the obj is not None"""
    if obj:
        return format_html('<a href="{}">{}</a>', obj.get_absolute_url(), obj)
    else:
        return "None"


@register.simple_tag
def cond_link(cond, url, text, **kwargs):
    """Always show the text, but wrap in a link to URL conditionally"""
    if cond:
        attrs = " ".join(f'{attr}="{value}"' for attr, value in kwargs.items())
        return format_html('<a href="{}"{}>{}</a>', url, attrs, text)
    else:
        return text


@register.filter
@stringfilter
def company_title(companies):
    """Format possibly multiple companies for the title"""
    if "\n" in companies:
        return companies.split("\n")[0] + ", et al"
    else:
        return companies


@register.filter(name="abs")
def abs_filter(value):
    """Absolute value of a number"""
    return abs(value)


@register.filter(name="not")
def not_filter(value):
    """Boolean not"""
    return not value


email_re = re.compile(
    r"[a-zA-Z0-9._%+-]{1,64}@(?P<domain>[a-zA-Z0-9.-]{1,255}\.[a-zA-Z]{2,4})"
)

login_link = re.compile(r"https://accounts.muckrock.com/accounts/login/\?next=[\S]*")
upload_link = re.compile(r"https://www.muckrock.com/respond/[0-9]+/")


def email_redactor(match):
    """Don't redact muckrock emails"""
    if match.group("domain") != "requests.muckrock.com":
        return match.group(0)
    else:
        return "requests@muckrock.com"


@register.filter("fieldtype")
def fieldtype(field):
    """Returns the name of the class."""
    return field.field.widget.__class__.__name__


@register.filter
def redact_emails(text):
    """Redact various information from text"""
    # redact special request emails
    text = email_re.sub(email_redactor, text)
    # redact login links
    text = login_link.sub("https://www.muckrock.com/", text)
    # redact agency direct upload links
    text = upload_link.sub("https://www.muckrock.com/", text)
    return text


# http://stackoverflow.com/questions/1278042/
# in-django-is-there-an-easy-way-to-render-a-text-field-as-a-template-in-a-templ
# /1278507#1278507


@register.tag(name="evaluate")
def do_evaluate(parser, token):
    """
    tag usage {% evaluate object.textfield %}
    """
    # pylint: disable=unused-argument
    try:
        _, variable = token.split_contents()
    except ValueError:
        raise template.TemplateSyntaxError(
            "%r tag requires a single argument" % token.contents.split()[0]
        )
    return EvaluateNode(variable)


class EvaluateNode(template.Node):
    """Node for do_evaluate"""

    def __init__(self, variable):
        self.variable = template.Variable(variable)

    def render(self, context):
        try:
            content = self.variable.resolve(context)
            tmpl = template.Template(content)
            return tmpl.render(context)
        except (template.VariableDoesNotExist, template.TemplateSyntaxError):
            return "Error rendering", self.variable


@register.inclusion_tag("tags/tag_manager.html", takes_context=True)
def tag_manager(context, mr_object):
    """Template tag to insert a tag manager component"""
    try:
        tags = mr_object.tags.all()
    except AttributeError:
        tags = None
    try:
        owner = mr_object.user
    except AttributeError:
        owner = None
    if isinstance(mr_object, FOIARequest):
        is_authorized = mr_object.has_perm(context["user"], "change")
    else:
        is_authorized = context["user"].is_staff or context["user"] == owner
    form = TagManagerForm(initial={"tags": tags})
    return {
        "tags": tags,
        "form": form,
        "is_authorized": is_authorized,
        "endpoint": mr_object.get_absolute_url(),
    }


@register.inclusion_tag("project/component/manager.html", takes_context=True)
def project_manager(context, mr_object):
    """Template tag to insert a project manager component"""
    user = context["user"]
    try:
        projects = mr_object.projects.get_viewable(user)
    except AttributeError:
        projects = None
    try:
        owner = mr_object.user
    except AttributeError:
        owner = None
    authorized = user.is_staff or user == owner
    form = ProjectManagerForm(
        initial={"projects": [project.pk for project in projects]}, user=user
    )
    has_projects = user.is_authenticated and user.projects.exists()
    return {
        "projects": projects,
        "form": form,
        "authorized": authorized,
        "endpoint": mr_object.get_absolute_url(),
        "has_projects": has_projects,
    }


@register.inclusion_tag("lib/newsletter.html", takes_context=True)
def newsletter(context, list_id=None, label=None, cta=None):
    """Template tag to insert a newsletter signup form."""
    list_id = settings.MAILCHIMP_LIST_DEFAULT if list_id is None else list_id
    label = "For the Record" if label is None else label
    cta = (
        "Keep up on new releases, projects and reporting"
        " with MuckRock's weekly newsletter"
        if cta is None
        else cta
    )
    is_default = list_id == settings.MAILCHIMP_LIST_DEFAULT
    request = context["request"]
    initial_data = {"list": list_id}
    if request.user.is_authenticated:
        initial_data["email"] = request.user.email
    newsletter_form = NewsletterSignupForm(initial=initial_data)
    return {
        "request": request,
        "label": label,
        "cta": cta,
        "is_default": is_default,
        "newsletter_form": newsletter_form,
    }


@register.filter
def display_eml(foia_file):
    """Extract text from eml file for display"""
    msg = Parser().parse(foia_file.ffile)
    if msg.get_content_type() == "text/plain":
        return msg.get_payload(decode=True)
    if msg.get_content_type() == "multipart/alternative":
        for sub_msg in msg.get_payload():
            if sub_msg.get_content_type() == "text/plain":
                return sub_msg.get_payload(decode=True)
    return ""


@register.filter
def get_item(dictionary, key):
    """Get an item from a dictionary template filter"""
    return dictionary.get(key)


@register.filter
def get_attr(obj, attr):
    """Get an attribute from an object"""
    return getattr(obj, attr)


@register.filter
def smartypants(text):
    """Renders typographically-correct quotes with the smartpants library"""
    smart_text = _smartypants.smartypants(text)
    return mark_safe(clean_html(smart_text))


MARKDOWN_ALLOWED_TAGS = ALLOWED_TAGS | {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "img",
    "iframe",
    "a",
}
MARKDOWN_ALLOWED_ATTRIBUTES = {
    **ALLOWED_ATTRIBUTES,
    "iframe": {
        "src",
        "width",
        "height",
        "frameborder",
        "marginheight",
        "marginwidth",
    },
    "img": {"src", "alt", "title", "width", "height"},
    "a": {"href", "title", "name"},
}

# markdown-it's typographic replacements are left off: they turn the "(c)" in
# legal citations such as 552(b)(c) into a copyright sign.
_commonmark = MarkdownIt(
    "commonmark", {"breaks": True, "linkify": True, "typographer": True}
).enable(["linkify", "smartquotes"])


@register.filter(name="markdown")
@stringfilter
def markdown_filter(text, _safe=None):
    """Take the provided markdown-formatted text and convert it to HTML."""
    # First render Markdown
    extensions = [
        "markdown.extensions.smarty",
        "markdown.extensions.tables",
        "markdown.extensions.codehilite",
        "markdown.extensions.fenced_code",
        "markdown.extensions.md_in_html",
        "pymdownx.magiclink",
    ]
    markdown_text = markdown.markdown(text, extensions=extensions)
    # allows sanitizing to be avoided
    if _safe == "safe":
        sanitized_text = markdown_text
    else:
        sanitized_text = clean_html(
            markdown_text,
            tags=MARKDOWN_ALLOWED_TAGS,
            attributes=MARKDOWN_ALLOWED_ATTRIBUTES,
        )
    return mark_safe(sanitized_text)


@register.filter(name="commonmark")
@stringfilter
def commonmark_filter(text):
    """Render CommonMark as sanitized HTML, parsed as the Markdown editor parses it.

    A single line break in the text is kept as a line break.
    """
    return mark_safe(
        clean_html(
            _commonmark.render(text),
            tags=MARKDOWN_ALLOWED_TAGS | {"br"},
            attributes=MARKDOWN_ALLOWED_ATTRIBUTES,
        )
    )


@register.filter
def nofollow(value):
    """Add rel="nofollow" to all anchor tags"""
    r_nofollow = re.compile("<a (?![^>]*rel=[\"']nofollow['\"])")
    s_nofollow = '<a rel="nofollow" '
    return mark_safe(r_nofollow.sub(s_nofollow, value))


class CacheNode(Node):
    """Cache Node for condtional cache tag"""

    def __init__(
        self,
        nodelist,
        expire_time_var,
        fragment_name,
        vary_on,
        cache_name,
        compress=False,
    ):
        self.nodelist = nodelist
        self.expire_time_var = expire_time_var
        self.fragment_name = fragment_name
        self.vary_on = vary_on
        self.cache_name = cache_name
        self.compress = compress

    def _resolve_vars(self, context):
        """Error handling for resolving vars"""
        try:
            expire_time = self.expire_time_var.resolve(context)
        except VariableDoesNotExist:
            raise TemplateSyntaxError(
                '"cache" tag got an unknown variable: %r' % self.expire_time_var.var
            )
        if expire_time is not None:
            try:
                expire_time = int(expire_time)
            except (ValueError, TypeError):
                raise TemplateSyntaxError(
                    '"cache" tag got a non-integer timeout value: %r' % expire_time
                )
        if self.cache_name:
            try:
                cache_name = self.cache_name.resolve(context)
            except VariableDoesNotExist:
                raise TemplateSyntaxError(
                    '"cache" tag got an unknown variable: %r' % self.cache_name.var
                )
            try:
                fragment_cache = caches[cache_name]
            except InvalidCacheBackendError:
                raise TemplateSyntaxError(
                    "Invalid cache name specified for cache tag: %r" % cache_name
                )
        else:
            try:
                fragment_cache = caches["template_fragments"]
            except InvalidCacheBackendError:
                fragment_cache = caches["default"]

        return (expire_time, fragment_cache)

    def render(self, context):
        """Render the cached fragment"""
        expire_time, fragment_cache = self._resolve_vars(context)

        # if expire time is 0 do not cache
        # memcached backend does no allow for 0 for no caching so do it here
        if expire_time != 0:
            vary_on = [var.resolve(context) for var in self.vary_on]
            cache_key = make_template_fragment_key(self.fragment_name, vary_on)
            value = fragment_cache.get(cache_key)
            if value is not None and self.compress:
                value = zlib.decompress(value).decode("utf8")
            if value is None:
                value = self.nodelist.render(context)
                if self.compress:
                    fragment_cache.set(
                        cache_key, zlib.compress(value.encode("utf8")), expire_time
                    )
                else:
                    fragment_cache.set(cache_key, value, expire_time)
            return value
        else:
            return self.nodelist.render(context)


def parse_cache(parser, token):
    """Do the parsing for custom cache tags"""
    nodelist = parser.parse(("endcache",))
    parser.delete_first_token()
    tokens = token.split_contents()
    if len(tokens) < 3:
        raise TemplateSyntaxError("'%r' tag requires at least 2 arguments." % tokens[0])
    if len(tokens) > 3 and tokens[-1].startswith("using="):
        cache_name = parser.compile_filter(tokens[-1][len("using=") :])
        tokens = tokens[:-1]
    else:
        cache_name = None
    return (
        nodelist,
        parser.compile_filter(tokens[1]),
        tokens[2],  # fragment_name can't be a variable.
        [parser.compile_filter(t) for t in tokens[3:]],
        cache_name,
    )


@register.tag("cond_cache")
def do_cache(parser, token):
    """Cache tag that can use 0 expire time to not cache"""
    return CacheNode(*parse_cache(parser, token))


@register.tag("compress_cache")
def do_compress_cache(parser, token):
    """Cache tag that can compress its contents"""
    return CacheNode(*parse_cache(parser, token), compress=True)


@register.tag
def sorl_thumbnail(parser, token):
    """Wrapper for sorl thumbnail tag to resolve name clash with easy thumbnails"""
    return thumbnail(parser, token)


@register.filter
def nbsp(value):
    """Replace spaces with non-breaking spaces"""
    return mark_safe("&nbsp;".join(value.split(" ")))


@register.filter
def moderation_hl(text):
    """Highlight keywords which set off the moderation filter"""
    for keyword in config.MODERATION_KEYWORDS.split("\n"):
        compiled = re.compile(f"({re.escape(keyword)})", re.IGNORECASE)
        text = compiled.sub(r"<em>\1</em>", text)
    for regex in config.MODERATION_REGEX.split("\n"):
        text = re.sub(rf"({regex})", r"<em>\1</em>", text)
    return mark_safe(text)
