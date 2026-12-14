import uuid

from django.db import migrations, models


def _uuid_field():
    return models.UUIDField(default=uuid.uuid4, editable=False, unique=True,
                            verbose_name="Identifiant global")


class Migration(migrations.Migration):

    dependencies = [
        ("documents", "0008_fill_document_uuid"),
    ]

    operations = [
        migrations.AlterField(model_name=name, name="uuid", field=_uuid_field())
        for name in ("invoice", "quote", "deliverynote")
    ]
