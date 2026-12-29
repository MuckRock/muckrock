"""
Filters for FOIA models
"""

# Django
from django import forms
from django.contrib.auth.models import User
from django.db.models import Exists, OuterRef, Q

# Standard Library
import re

# Third Party
import django_filters
from dal import forward

# MuckRock
from muckrock.agency.models import Agency
from muckrock.communication.models import EmailAddress, PhoneNumber
from muckrock.core import autocomplete
from muckrock.core.filters import BLANK_STATUS, NULL_BOOLEAN_CHOICES, DateRangeWidget
from muckrock.foia.models import EMBARGO_CHOICES, FOIACommunication, FOIARequest
from muckrock.foia.models.log import FOIALogEntry
from muckrock.foia.processing import PROCESSING_TASKS
from muckrock.project.models import Project
from muckrock.tags.models import Tag
from muckrock.task.constants import SNAIL_MAIL_CATEGORIES


def visible_communications(request):
    """Communications the user can see, staff also see hidden ones"""
    if request is not None and request.user.is_staff:
        return FOIACommunication.objects.all()
    return FOIACommunication.objects.visible()


class JurisdictionFilterSet(django_filters.FilterSet):
    """Mix in for including state inclusive jurisdiction filter"""

    jurisdiction = django_filters.CharFilter(
        widget=autocomplete.Select2MultipleSI(
            url="jurisdiction-state-inclusive-autocomplete",
            attrs={"data-placeholder": "Search jurisdictions", "data-html": True},
        ),
        method="filter_jurisdiction",
        label="Jurisdiction",
    )
    value_format = re.compile(r"\d+-(True|False)")
    jurisdiction_field = "agency__jurisdiction"

    def filter_jurisdiction(self, queryset, name, _value):
        """Filter jurisdction, allowing for state inclusive searches"""
        # pylint: disable=unused-argument
        values = self.request.GET.getlist("jurisdiction")
        query = Q()
        for value in values:
            if not self.value_format.match(value):
                continue
            pk, include_local = value.split("-")
            include_local = include_local == "True"
            query |= Q(**{"{}__pk".format(self.jurisdiction_field): pk})
            if include_local:
                query |= Q(**{"{}__parent__pk".format(self.jurisdiction_field): pk})
        return queryset.filter(query)


class CommunicationDateRangeFilterSet(django_filters.FilterSet):
    """Mix in for filtering requests by the dates of their communications"""

    date_range = django_filters.DateFromToRangeFilter(
        method="filter_communication_date_range",
        label="Date Range",
        widget=DateRangeWidget(),
    )

    def filter_communication_date_range(self, queryset, name, value):
        """Match requests with a communication inside the given date range."""
        # pylint: disable=unused-argument
        comms = visible_communications(self.request)
        if value.start is not None:
            comms = comms.filter(datetime__gte=value.start)
        if value.stop is not None:
            comms = comms.filter(datetime__lte=value.stop)
        return queryset.filter(id__in=comms.values("foia_id"))


class CommunicationFileFilterSet(django_filters.FilterSet):
    """Mix in for filtering requests by the files on their communications"""

    has_files = django_filters.BooleanFilter(
        method="filter_has_files",
        label="Has Files",
        widget=forms.Select(choices=NULL_BOOLEAN_CHOICES),
    )

    minimum_pages = django_filters.NumberFilter(
        method="filter_minimum_pages",
        label="Min. Pages",
        widget=forms.NumberInput(),
    )
    file_types = django_filters.CharFilter(
        method="filter_file_types",
        label="File Types",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.request is None or not self.request.user.is_authenticated:
            # Only logged in users can filter requests by whether they have files
            # to deter untrackable scraping
            self.filters.pop("has_files")

    def filter_minimum_pages(self, queryset, name, value):
        """Match requests with at least one file of `value` or more pages"""
        # pylint: disable=unused-argument
        # 0 skips the filter because that's just the whole corpus
        if value == 0:
            return queryset
        comms = visible_communications(self.request).filter(files__pages__gte=value)
        return queryset.filter(id__in=comms.values("foia_id"))

    def filter_file_types(self, queryset, name, value):
        """Match requests with at least one file
        ending in any of the given extensions."""
        # pylint: disable=unused-argument
        query = Q()
        for file_type in value.split(","):
            extension = file_type.strip().lstrip(".")
            if not extension:
                continue
            query |= Q(files__ffile__iendswith=f".{extension}")
        if not query:
            return queryset
        comms = visible_communications(self.request).filter(query)
        return queryset.filter(id__in=comms.values("foia_id"))

    def filter_has_files(self, queryset, name, value):
        """Match requests that have, or do not have, at least one file"""
        # pylint: disable=unused-argument
        comms = visible_communications(self.request).filter(
            foia=OuterRef("pk"), files__isnull=False
        )
        if value:
            return queryset.filter(Exists(comms))
        return queryset.exclude(Exists(comms))


class FOIARequestFilterSet(
    JurisdictionFilterSet, CommunicationDateRangeFilterSet, CommunicationFileFilterSet
):
    """Allows filtering a request by status, agency, jurisdiction, user, or tags."""

    status = django_filters.ChoiceFilter(choices=BLANK_STATUS)
    user = django_filters.ModelMultipleChoiceFilter(
        field_name="composer__user",
        label="User",
        queryset=User.objects.all(),
        widget=autocomplete.ModelSelect2Multiple(
            url="user-autocomplete",
            attrs={"data-placeholder": "Search users", "data-minimum-input-length": 2},
        ),
    )
    agency = django_filters.ModelMultipleChoiceFilter(
        queryset=Agency.objects.get_approved(),
        widget=autocomplete.ModelSelect2Multiple(
            url="agency-autocomplete", attrs={"data-placeholder": "Search agencies"}
        ),
    )
    projects = django_filters.ModelMultipleChoiceFilter(
        field_name="projects",
        queryset=lambda request: Project.objects.get_viewable(request.user),
        widget=autocomplete.ModelSelect2Multiple(
            url="project-autocomplete", attrs={"data-placeholder": "Search projects"}
        ),
    )
    tags = django_filters.ModelMultipleChoiceFilter(
        field_name="tags__name",
        queryset=Tag.objects.all(),
        label="Tags",
        widget=autocomplete.ModelSelect2Multiple(
            url="tag-autocomplete", attrs={"data-placeholder": "Search tags"}
        ),
    )
    has_embargo = django_filters.ChoiceFilter(
        field_name="embargo_status",
        choices=EMBARGO_CHOICES,
    )
    has_crowdfund = django_filters.BooleanFilter(
        field_name="crowdfund",
        label="Has Crowdfund",
        lookup_expr="isnull",
        exclude=True,
        widget=forms.Select(choices=NULL_BOOLEAN_CHOICES),
    )

    class Meta:
        model = FOIARequest
        fields = ["status", "user", "agency", "jurisdiction", "projects"]


class MyFOIARequestFilterSet(
    JurisdictionFilterSet, CommunicationDateRangeFilterSet, CommunicationFileFilterSet
):
    """Allows filtering a request by status, agency, jurisdiction, or tags."""

    status = django_filters.ChoiceFilter(choices=BLANK_STATUS)
    agency = django_filters.ModelMultipleChoiceFilter(
        queryset=Agency.objects.get_approved(),
        widget=autocomplete.ModelSelect2Multiple(
            url="agency-autocomplete", attrs={"data-placeholder": "Search agencies"}
        ),
    )
    tags = django_filters.ModelMultipleChoiceFilter(
        field_name="tags__name",
        queryset=Tag.objects.all(),
        label="Tags",
        widget=autocomplete.ModelSelect2Multiple(
            url="tag-autocomplete", attrs={"data-placeholder": "Search tags"}
        ),
    )
    has_embargo = django_filters.ChoiceFilter(
        field_name="embargo_status",
        choices=EMBARGO_CHOICES,
    )
    has_crowdfund = django_filters.BooleanFilter(
        field_name="crowdfund",
        lookup_expr="isnull",
        exclude=True,
        widget=forms.Select(choices=NULL_BOOLEAN_CHOICES),
    )

    class Meta:
        model = FOIARequest
        fields = ["status", "agency", "jurisdiction"]


class ProcessingFOIARequestFilterSet(JurisdictionFilterSet):
    """Allows filtering a request by user, agency, jurisdiction, or tags."""

    user = django_filters.ModelMultipleChoiceFilter(
        field_name="composer__user",
        label="User",
        queryset=User.objects.all(),
        widget=autocomplete.ModelSelect2Multiple(
            url="user-autocomplete",
            attrs={"data-placeholder": "Search users", "data-minimum-input-length": 2},
        ),
    )
    exclude_user = django_filters.ModelMultipleChoiceFilter(
        field_name="composer__user",
        label="Exclude Users",
        queryset=User.objects.all(),
        exclude=True,
        widget=autocomplete.ModelSelect2Multiple(
            url="user-autocomplete",
            attrs={"data-placeholder": "Search users", "data-minimum-input-length": 2},
        ),
    )
    agency = django_filters.ModelMultipleChoiceFilter(
        queryset=Agency.objects.get_approved(),
        widget=autocomplete.ModelSelect2Multiple(
            url="agency-autocomplete", attrs={"data-placeholder": "Search agencies"}
        ),
    )
    tags = django_filters.ModelMultipleChoiceFilter(
        field_name="tags__name",
        queryset=Tag.objects.all(),
        label="Tags",
        widget=autocomplete.ModelSelect2Multiple(
            url="tag-autocomplete", attrs={"data-placeholder": "Search tags"}
        ),
    )

    assignee = django_filters.ModelMultipleChoiceFilter(
        label="Assignee",
        queryset=User.objects.all(),
        method="filter_assignee",
        widget=autocomplete.ModelSelect2Multiple(
            url="user-autocomplete",
            attrs={"data-placeholder": "Search users"},
            forward=(forward.Const(True, "tasks"),),
        ),
    )
    exclude_assignee = django_filters.ModelMultipleChoiceFilter(
        label="Exclude Assignees",
        queryset=User.objects.all(),
        method="filter_exclude_assignee",
        widget=autocomplete.ModelSelect2Multiple(
            url="user-autocomplete",
            attrs={"data-placeholder": "Search users"},
            forward=(forward.Const(True, "tasks"),),
        ),
    )
    task_type = django_filters.ChoiceFilter(
        label="Task Type",
        choices=[(key, task_type.label) for key, task_type in PROCESSING_TASKS.items()],
        method="filter_task_type",
    )

    class Meta:
        model = FOIARequest
        fields = ["user", "exclude_user", "agency", "jurisdiction"]

    @staticmethod
    def has_open_task(task_types, **filters):
        """Matches requests with an open task of one of these types"""
        condition = Q()
        for task_type in task_types:
            condition |= Exists(task_type.open_tasks().filter(**filters))
        return condition

    def filter_assignee(self, queryset, name, value):
        """Requests with any open task assigned to one of these users"""
        # pylint: disable=unused-argument
        if not value:
            return queryset
        return queryset.filter(
            self.has_open_task(PROCESSING_TASKS.values(), assigned__in=value)
        )

    def filter_exclude_assignee(self, queryset, name, value):
        """Requests with no open task assigned to any of these users"""
        # pylint: disable=unused-argument
        if not value:
            return queryset
        return queryset.exclude(
            self.has_open_task(PROCESSING_TASKS.values(), assigned__in=value)
        )

    def filter_task_type(self, queryset, name, value):
        """Requests with an open task of this type"""
        # pylint: disable=unused-argument
        return queryset.filter(self.has_open_task([PROCESSING_TASKS[value]]))


class AgencyFOIARequestFilterSet(CommunicationDateRangeFilterSet):
    """Filters for agency users"""

    user = django_filters.ModelMultipleChoiceFilter(
        field_name="composer__user",
        label="User",
        queryset=User.objects.all(),
        widget=autocomplete.ModelSelect2Multiple(
            url="user-autocomplete",
            attrs={"data-placeholder": "Search users", "data-minimum-input-length": 2},
        ),
    )
    tags = django_filters.ModelMultipleChoiceFilter(
        field_name="tags__name",
        queryset=Tag.objects.all(),
        label="Tags",
        widget=autocomplete.ModelSelect2Multiple(
            url="tag-autocomplete", attrs={"data-placeholder": "Search tags"}
        ),
    )

    class Meta:
        model = FOIARequest
        fields = ["user"]


class FOIACommunicationFilterSet(django_filters.FilterSet):
    """Filters for communications"""

    response = django_filters.BooleanFilter(
        field_name="response",
        label="Direction",
        widget=forms.Select(
            choices=[(None, "----------"), (True, "Inbound"), (False, "Outbound")]
        ),
    )
    agency = django_filters.ModelMultipleChoiceFilter(
        queryset=Agency.objects.get_approved(),
        field_name="foia__agency",
        label="Agency",
        widget=autocomplete.ModelSelect2Multiple(
            url="agency-autocomplete", attrs={"data-placeholder": "Search agencies"}
        ),
    )
    status = django_filters.ChoiceFilter(choices=BLANK_STATUS)
    category = django_filters.ChoiceFilter(choices=SNAIL_MAIL_CATEGORIES)
    from_email = django_filters.ModelMultipleChoiceFilter(
        queryset=EmailAddress.objects.all(),
        field_name="emails__from_email",
        label="From Email",
        widget=autocomplete.ModelSelect2Multiple(
            url="email-autocomplete", attrs={"data-placeholder": "Search emails"}
        ),
    )
    to_email = django_filters.ModelMultipleChoiceFilter(
        queryset=EmailAddress.objects.all(),
        field_name="emails__to_emails",
        label="To Email",
        widget=autocomplete.ModelSelect2Multiple(
            url="email-autocomplete", attrs={"data-placeholder": "Search emails"}
        ),
    )
    fax = django_filters.ModelMultipleChoiceFilter(
        queryset=PhoneNumber.objects.filter(type="fax"),
        field_name="faxes__to_number",
        label="Fax Number",
        widget=autocomplete.ModelSelect2Multiple(
            url="fax-autocomplete", attrs={"data-placeholder": "Search fax numbers"}
        ),
    )

    type = django_filters.ChoiceFilter(
        label="Type",
        method="filter_type",
        choices=[
            ("emails", "Email"),
            ("faxes", "Fax"),
            ("mails", "Mail"),
            ("web_comms", "Web"),
            ("portals", "Portal"),
        ],
    )

    date_range = django_filters.DateFromToRangeFilter(
        field_name="datetime",
        label="Date Range",
        lookup_expr="contains",
        widget=DateRangeWidget(),
    )

    def filter_type(self, queryset, name, value):
        """Filter communications with certain types"""
        # pylint: disable=unused-argument
        if value is None:
            return queryset

        return queryset.exclude(**{value: None})


class FOIAFileFilterSet(django_filters.FilterSet):
    """Filters for files"""

    date_range = django_filters.DateFromToRangeFilter(
        field_name="datetime",
        label="Date Range",
        lookup_expr="contains",
        widget=DateRangeWidget(),
    )


class FOIALogEntryFilterSet(django_filters.FilterSet):
    """Filters for files"""

    agency = django_filters.ModelMultipleChoiceFilter(
        queryset=Agency.objects.with_logs(),
        widget=autocomplete.ModelSelect2Multiple(
            url="agency-foialog-autocomplete",
            attrs={"data-placeholder": "Search agencies"},
        ),
        field_name="foia_log__agency",
    )
    date_requested = django_filters.DateFromToRangeFilter(
        field_name="date_requested",
        label="Date Requested",
        lookup_expr="contains",
        widget=DateRangeWidget(),
    )

    class Meta:
        model = FOIALogEntry
        fields = ["agency", "requester", "date_requested"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = kwargs["request"].user
        if user.is_anonymous or user.profile.feature_level < 1:
            self.filters.pop("requester")
