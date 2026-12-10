"""
Tests for agency tasks
"""

# Django
from django.conf import settings
from django.core import mail
from django.test import TestCase

# Standard Library
import csv
import io

# Third Party
import boto3
from moto import mock_aws

# MuckRock
from muckrock.agency.tasks import MassImport
from muckrock.core.factories import AgencyFactory, UserFactory
from muckrock.jurisdiction.factories import FederalJurisdictionFactory


@mock_aws
class TestMassImport(TestCase):
    """Mass import reads a CSV from S3 and writes its results back to S3"""

    def setUp(self):
        self.s3 = boto3.client("s3")
        self.s3.create_bucket(Bucket=settings.AWS_STORAGE_BUCKET_NAME)
        self.agency = AgencyFactory(
            name="Central Intelligence Agency",
            jurisdiction=FederalJurisdictionFactory(),
        )

    def test_matches_uploaded_agencies_and_emails_the_results(self):
        """Each uploaded row is matched and the results CSV is emailed to the user"""
        self.s3.put_object(
            Bucket=settings.AWS_STORAGE_BUCKET_NAME,
            Key="import.csv",
            Body="agency,jurisdiction\n"
            "Central Intelligence Agency,United States of America\n".encode(),
        )
        user = UserFactory()
        task = MassImport(
            user.pk,
            f"s3://{settings.AWS_STORAGE_BUCKET_NAME}/import.csv",
            match=True,
            dry=False,
        )

        task.run()

        body = self.s3.get_object(Bucket=task.bucket, Key=task.file_key)["Body"]
        rows = list(csv.DictReader(io.StringIO(body.read().decode())))
        assert len(rows) == 1
        assert rows[0]["agency_status"] == "exact match"
        assert rows[0]["match_agency_id"] == str(self.agency.pk)
        assert mail.outbox[0].to == [user.email]
