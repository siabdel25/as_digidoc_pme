"""Attribue un UUID distinct à chaque document existant (les trois tables)."""

import uuid

from django.db import migrations


def fill_uuids(apps, schema_editor):
    for model_name in ("Invoice", "Quote", "DeliveryNote"):
        model = apps.get_model("documents", model_name)
        for pk in model.objects.filter(uuid__isnull=True).values_list("pk", flat=True):
            model.objects.filter(pk=pk).update(uuid=uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ("documents", "0007_p1_uuid_trash_push"),
    ]

    operations = [
        migrations.RunPython(fill_uuids, migrations.RunPython.noop),
    ]
