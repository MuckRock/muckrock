"""
FOIA forms for composing requests
"""

# Django
from django import forms
from django.conf import settings
from django.contrib.auth.models import User

# Third Party
from dal import forward
from dal.autocomplete import TaggitSelect2
from requests.exceptions import HTTPError
from taggit.forms import TagField

# MuckRock
from muckrock.accounts.forms import BuyRequestForm
from muckrock.accounts.utils import mini_login
from muckrock.agency.models import Agency
from muckrock.core import autocomplete
from muckrock.foia.forms.comms import ContactInfoForm
from muckrock.foia.models import FOIAComposer
from muckrock.foia.utils import filing_blocked_message

# More states than a request could go to
MAX_LETTERS = 60
# An agency's own letter, or the one for every agency in a state or locality
LETTER_KINDS = ("agencies", "jurisdictions")


def use_composer_editor(user):
    """Does this user get the editor with a list toolbar for the request text?"""
    setting = settings.COMPOSER_MARKDOWN_EDITOR
    return setting == "all" or (setting == "staff" and user.is_staff)


class BaseComposerForm(forms.ModelForm):
    """This form creates and updates FOIA composers"""

    title = forms.CharField(
        widget=forms.TextInput(
            attrs={"placeholder": "Add a title", "class": "submit-required"}
        ),
        max_length=255,
        required=False,
        help_text='i.e., "John Doe Arrest Report" or "2017 Agency Leadership '
        'Calendars". Agencies may see this on emailed requests.',
    )
    requested_docs = forms.CharField(
        widget=forms.Textarea(
            attrs={
                "placeholder": "Write a short description of the documents you are "
                "looking for. The more specific you can be, the better.",
                "class": "submit-required",
            }
        ),
        required=False,
        max_length=settings.REQUESTED_DOCS_MAX_LENGTH,
    )
    agencies = forms.ModelMultipleChoiceField(
        queryset=Agency.objects.get_approved(),
        widget=autocomplete.ModelSelect2Multiple(
            url="agency-composer-autocomplete",
            attrs={
                "data-placeholder": "Agency's name, followed by location",
                "data-minimum-input-length": 2,
                "data-allow-clear": False,
            },
            forward=(forward.Self(),),
        ),
        required=False,
        help_text="i.e., Police Department, Austin, TX or Office of the "
        "Governor, Arkansas",
    )
    edited_boilerplate = forms.BooleanField(
        required=False, label="Edit Template Language"
    )
    letters = forms.JSONField(required=False, widget=forms.HiddenInput())
    embargo = forms.BooleanField(
        required=False,
        help_text="Embargoing a request keeps it completely private from "
        "other users until the embargo date you set. "
        "You may change this whenever you want.",
    )
    permanent_embargo = forms.BooleanField(required=False)
    tags = TagField(
        widget=TaggitSelect2(
            url="tag-autocomplete",
            attrs={"data-placeholder": "Search tags", "data-width": "100%"},
        ),
        help_text="Separate tags with commas.",
        required=False,
    )
    parent = forms.ModelChoiceField(
        queryset=FOIAComposer.objects.none(), required=False, widget=forms.HiddenInput()
    )
    action = forms.ChoiceField(
        choices=[("save", "Save"), ("submit", "Submit"), ("delete", "Delete")],
        widget=forms.HiddenInput(),
    )
    certified = forms.ChoiceField(
        choices=[
            (None, "-----"),
            ("certified", "Certified"),
            ("certified_return_receipt", "Certified Return Receipt"),
            ("registered", "Registered"),
        ],
        required=False,
        help_text="Send certified mail - these options are currently for staff "
        "only and cost money.  Please be sure you understand what you are doing "
        "before selecting one.",
    )

    no_proxy = forms.BooleanField(
        initial=False,
        required=False,
        label="Do not use a proxy to file this request",
        help_text="You will be repsonsible for proving any citizenship requirements "
        "to the agency on your own",
    )

    register_full_name = forms.CharField(
        label="Full Name or Handle (Public)", required=False
    )
    register_email = forms.EmailField(label="Email", required=False)
    register_newsletter = forms.BooleanField(
        initial=True,
        required=False,
        label="Get MuckRock's weekly newsletter with " "FOIA news, tips, and more",
    )

    login_username = forms.CharField(label="Username", required=False)
    login_password = forms.CharField(
        label="Password", widget=forms.PasswordInput(), required=False
    )

    class Meta:
        model = FOIAComposer
        fields = [
            "title",
            "agencies",
            "requested_docs",
            "edited_boilerplate",
            "letters",
            "embargo",
            "permanent_embargo",
            "tags",
            "parent",
            "register_full_name",
            "register_email",
            "register_newsletter",
        ]

    def __init__(self, *args, **kwargs):
        if not hasattr(self, "_user"):
            self._user = kwargs.pop("user")
        self.request = kwargs.pop("request")
        super().__init__(*args, **kwargs)
        if self._user.is_authenticated:
            del self.fields["register_full_name"]
            del self.fields["register_email"]
            del self.fields["register_newsletter"]
            del self.fields["login_username"]
            del self.fields["login_password"]
        if not self._user.has_perm("foia.embargo_foiarequest"):
            del self.fields["embargo"]
        if not self._user.has_perm("foia.embargo_perm_foiarequest"):
            del self.fields["permanent_embargo"]
        if not self._user.is_staff:
            del self.fields["certified"]
        if use_composer_editor(self._user):
            self.fields["requested_docs"].widget.attrs["data-markdown-editor"] = ""
        else:
            del self.fields["letters"]
        self.fields["parent"].queryset = FOIAComposer.objects.get_viewable(
            self._user
        ).distinct()
        self.fields["agencies"].user = self._user
        self.fields["agencies"].queryset = Agency.objects.get_approved_and_pending(
            self._user
        )

    def save(self, commit=True, update_owners=True):
        """Update the composer's user and organization"""
        if update_owners:
            self.instance.user = self.request.user
            self.instance.organization = self.request.user.profile.organization
        return super().save(commit)

    def clean_register_email(self):
        """Do a case insensitive uniqueness check"""
        email = self.cleaned_data["register_email"]
        if email and User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "User with this email already exists. Please login first."
            )
        return email

    def clean_letters(self):
        """The requester's letters, by agency pk and by jurisdiction pk"""
        letters = self.cleaned_data.get("letters")
        if letters is None:
            return self.instance.letters
        if not (
            isinstance(letters, dict)
            and set(letters) <= set(LETTER_KINDS)
            and all(
                isinstance(texts, dict)
                and all(
                    key.isdigit() and isinstance(text, str)
                    for key, text in texts.items()
                )
                for texts in letters.values()
            )
        ):
            raise forms.ValidationError("Invalid letters")
        if sum(len(texts) for texts in letters.values()) > MAX_LETTERS:
            raise forms.ValidationError("Too many letters")
        cleaned = {
            kind: {key: text for key, text in texts.items() if text.strip()}
            for kind, texts in letters.items()
        }
        return {kind: texts for kind, texts in cleaned.items() if texts}

    def clean_title(self):
        """Make sure we have a non-blank(ish) title"""
        title = self.cleaned_data["title"].strip()
        if title:
            return title
        else:
            return "Untitled"

    def clean_agencies(self):
        """Remove exempt and uncooperative agencies"""
        return [
            a
            for a in self.cleaned_data["agencies"]
            if not (a.exempt or a.uncooperative)
        ]

    def clean(self):
        """Check cross field dependencies"""
        cleaned_data = super().clean()
        if cleaned_data.get("action") == "submit":
            for field in ["title", "requested_docs", "agencies"]:
                if not self.cleaned_data.get(field):
                    self.add_error(field, "This field is required when submitting")
        if cleaned_data.get("permanent_embargo"):
            cleaned_data["embargo"] = True
        if not self._user.is_authenticated:
            register = cleaned_data.get("register_full_name") and cleaned_data.get(
                "register_email"
            )
            login = cleaned_data.get("login_username") and cleaned_data.get(
                "login_password"
            )
            if not register and not login:
                raise forms.ValidationError(
                    "You must supply either registration information or "
                    "login information"
                )
            if login:
                try:
                    self._user = mini_login(
                        self.request,
                        cleaned_data.get("login_username"),
                        cleaned_data.get("login_password"),
                    )
                except HTTPError:
                    raise forms.ValidationError(
                        "Please enter a correct username and password"
                    )
        # check this last, as an anonymous user may have just logged in above
        if (
            cleaned_data.get("action") == "submit"
            and self._user.is_authenticated
            and not self._user.has_perm("foia.add_foiarequest")
        ):
            raise forms.ValidationError(filing_blocked_message(self._user))
        return cleaned_data


class ComposerForm(ContactInfoForm, BuyRequestForm, BaseComposerForm):
    """Composer form, including optional subforms"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Make sub-form fields non-required
        self.fields["num_requests"].required = False
        self.fields["stripe_token"].required = False

    def _clean_card_required(self, data):
        action = data.get("action")
        num_requests = data.get("num_requests", 0)
        num_requests = 0 if num_requests is None else num_requests

        require_payment = action == "submit" and num_requests > 0
        card_on_file = "use_card_on_file" in self.fields

        if (
            require_payment
            and card_on_file
            and not (data.get("use_card_on_file") or data.get("stripe_token"))
        ):
            self.add_error(
                "use_card_on_file",
                "You must use your card on file or enter a credit card number.",
            )

        if require_payment and not card_on_file and not data.get("stripe_token"):
            self.add_error(
                "stripe_token", "This field is required when making a purchase"
            )
