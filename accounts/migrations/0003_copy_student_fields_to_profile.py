"""Copy student details from CustomUser into a new CustomerProfile per user.

The CustomUser columns are left in place (dropped in phase 5), so reversing
this migration only deletes the profiles.
"""

from django.db import migrations


def copy_fields(apps, schema_editor):
    CustomUser = apps.get_model('accounts', 'CustomUser')
    CustomerProfile = apps.get_model('accounts', 'CustomerProfile')
    existing = set(CustomerProfile.objects.values_list('user_id', flat=True))
    CustomerProfile.objects.bulk_create([
        CustomerProfile(
            user_id=user.pk,
            suffix=user.suffix or '',
            birthday=user.birthday,
            gender=user.gender or '',
            contact_number=(user.contact_number or '')[:16],
            school=(user.school or '')[:150],
            degree_program=user.degree_program or '',
        )
        for user in CustomUser.objects.exclude(pk__in=existing)
    ])


def delete_profiles(apps, schema_editor):
    apps.get_model('accounts', 'CustomerProfile').objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_customerprofile_walletchallenge'),
    ]

    operations = [
        migrations.RunPython(copy_fields, delete_profiles),
    ]
