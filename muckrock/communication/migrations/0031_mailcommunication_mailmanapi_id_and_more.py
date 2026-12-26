from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('communication', '0030_emailaddress_no_reply'),
    ]

    operations = [
        migrations.AddField(
            model_name='mailcommunication',
            name='mailmanapi_id',
            field=models.CharField(blank=True, max_length=23, null=True, unique=True),
        ),
        migrations.AddField(
            model_name='mailcommunication',
            name='tracking_number',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
    ]
