"""
The open tasks that keep a request on the staff processing lists
"""

# Django
from django.db.models import OuterRef

# Standard Library
from typing import NamedTuple

# MuckRock
from muckrock.task.models import (
    MultiRequestTask,
    NewAgencyTask,
    PaymentInfoTask,
    PortalTask,
    SnailMailTask,
)


class ProcessingTask(NamedTuple):
    """A task type, and how its tasks join to a request"""

    label: str
    model: type
    foia_path: str
    foia_field: str

    @property
    def name(self):
        """The task model's class name"""
        return self.model.__name__

    def open_tasks(self):
        """Unresolved tasks of this type for the request in the outer query"""
        return self.model.objects.filter(
            resolved=False, **{self.foia_path: OuterRef(self.foia_field)}
        )


# A request with several open tasks shows the first type listed here
PROCESSING_TASKS = {
    "portal": ProcessingTask("Portal", PortalTask, "communication__foia", "pk"),
    "snail_mail": ProcessingTask(
        "Snail Mail", SnailMailTask, "communication__foia", "pk"
    ),
    "multirequest": ProcessingTask(
        "Multirequest", MultiRequestTask, "composer", "composer"
    ),
    "payment_info": ProcessingTask("Payment Info", PaymentInfoTask, "foia", "pk"),
    "new_agency": ProcessingTask("New Agency", NewAgencyTask, "agency", "agency"),
}
