import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("customercare", "0018_supportticket_os_details"),
        ("groups", "0014_remove_enterpriseinvitation_support_config"),
    ]

    operations = [
        migrations.AlterModelTable(
            name="zendeskorganization",
            table="customercare_zendeskorganization",
        ),
        migrations.RenameModel(
            old_name="ZendeskOrganization",
            new_name="CompanyIdentity",
        ),
        migrations.AlterField(
            model_name="companyidentity",
            name="group_profile",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="identity",
                to="groups.groupprofile",
            ),
        ),
    ]
