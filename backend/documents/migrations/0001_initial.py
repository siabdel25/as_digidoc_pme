# Généré par Django 6.1.4 — ajusté à la main (index GIN JSONB, cf. bas de fichier).

import django.db.models.deletion
import django_fsm.fields
import documents.models
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class GINIndexIfPostgres(migrations.RunSQL):
    """
    Crée un index GIN (JSONB) si le moteur est PostgreSQL, sinon no-op.

    - `ADD CONSTRAINT` sous `IF NOT EXISTS` n'existe pas pour les index créés
      par RunSQL qui n'ont pas de nom de contrainte : d'où `CREATE INDEX IF NOT
      EXISTS`, valide en SQL standard PostgreSQL ≥ 9.5 ;
    - SQLite (tests locaux, dev sans Docker) ignore simplement l'opération.
    """

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != "postgresql":
            return
        super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != "postgresql":
            return
        super().database_backwards(app_label, schema_editor, from_state, to_state)


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('contenttypes', '0002_remove_content_type_name'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='DeliveryNote',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('original_file', models.FileField(help_text='Image (JPEG/PNG) ou PDF, tel que reçu via la PWA ou le watcher.', max_length=255, upload_to=documents.models.document_upload_path, verbose_name='Fichier original')),
                ('source', models.CharField(choices=[('PWA', 'Application mobile'), ('WATCHER', 'Répertoire surveillé')], db_index=True, default='PWA', max_length=20, verbose_name="Canal d'ingestion")),
                ('uploaded_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('status', django_fsm.fields.FSMField(choices=[('PENDING', 'En attente'), ('PROCESSING', 'Traitement en cours'), ('SUBMITTED', 'À vérifier'), ('VERIFIED', 'Validé'), ('REJECTED', 'Rejeté')], db_index=True, default='PENDING', max_length=20, protected=True, verbose_name='Statut')),
                ('raw_json_data', models.JSONField(blank=True, default=dict, help_text='JSON structuré retourné par le pipeline OCR + Qwen 2.5-VL.', null=True, verbose_name='Données brutes IA (JSONB)')),
                ('extraction_status', models.CharField(blank=True, choices=[('OK', 'Extraction réussie'), ('PARTIAL', 'Extraction partielle'), ('FAILED', 'Extraction échouée')], default='', max_length=10, verbose_name="Qualité d'extraction")),
                ('confidence_score', models.FloatField(blank=True, null=True, verbose_name='Score de confiance (0 → 1)')),
                ('retry_count', models.PositiveSmallIntegerField(default=0, verbose_name='Tentatives')),
                ('error_message', models.TextField(blank=True, default='')),
                ('processed_at', models.DateTimeField(blank=True, null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('number', models.CharField(db_index=True, max_length=64, verbose_name='Numéro')),
                ('tracking_number', models.CharField(blank=True, db_index=True, max_length=128, verbose_name='Numéro de suivi')),
                ('carrier', models.CharField(blank=True, max_length=128, verbose_name='Transporteur')),
                ('delivered_at', models.DateTimeField(blank=True, null=True, verbose_name='Livré le')),
                ('uploaded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Téléversé par')),
            ],
            options={
                'verbose_name': 'Bon de livraison',
                'verbose_name_plural': 'Bons de livraison',
                'ordering': ['-uploaded_at'],
                'abstract': False,
                'indexes': [models.Index(fields=['status', '-uploaded_at'], name='deliverynote_status_date_idx')],
            },
        ),
        migrations.CreateModel(
            name='DocumentLineItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('object_id', models.PositiveIntegerField(verbose_name='ID du document')),
                ('position', models.PositiveSmallIntegerField(default=0, verbose_name='Ordre')),
                ('description', models.CharField(max_length=500, verbose_name='Désignation')),
                ('quantity', models.DecimalField(decimal_places=3, default=Decimal('1'), max_digits=10, verbose_name='Quantité')),
                ('unit_price', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, verbose_name='Prix unitaire HT')),
                ('tax_rate', models.DecimalField(decimal_places=2, default=Decimal('20.00'), max_digits=5, verbose_name='Taux TVA (%)')),
                ('content_type', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='contenttypes.contenttype', verbose_name='Type de document')),
            ],
            options={
                'verbose_name': 'Ligne de document',
                'verbose_name_plural': 'Lignes de document',
                'ordering': ['position', 'id'],
                'indexes': [models.Index(fields=['content_type', 'object_id'], name='lineitem_doctype_id_idx')],
            },
        ),
        migrations.CreateModel(
            name='DocumentStatusLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('object_id', models.PositiveIntegerField()),
                ('old_status', models.CharField(blank=True, max_length=20)),
                ('new_status', models.CharField(max_length=20)),
                ('transition_name', models.CharField(blank=True, max_length=50)),
                ('actor_label', models.CharField(blank=True, max_length=120)),
                ('message', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('content_type', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='contenttypes.contenttype')),
            ],
            options={
                'verbose_name': 'Historique de statut',
                'verbose_name_plural': 'Historiques de statut',
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['content_type', 'object_id', '-created_at'], name='statuslog_doctype_idx')],
            },
        ),
        migrations.CreateModel(
            name='Invoice',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('original_file', models.FileField(help_text='Image (JPEG/PNG) ou PDF, tel que reçu via la PWA ou le watcher.', max_length=255, upload_to=documents.models.document_upload_path, verbose_name='Fichier original')),
                ('source', models.CharField(choices=[('PWA', 'Application mobile'), ('WATCHER', 'Répertoire surveillé')], db_index=True, default='PWA', max_length=20, verbose_name="Canal d'ingestion")),
                ('uploaded_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('status', django_fsm.fields.FSMField(choices=[('PENDING', 'En attente'), ('PROCESSING', 'Traitement en cours'), ('SUBMITTED', 'À vérifier'), ('VERIFIED', 'Validé'), ('REJECTED', 'Rejeté')], db_index=True, default='PENDING', max_length=20, protected=True, verbose_name='Statut')),
                ('raw_json_data', models.JSONField(blank=True, default=dict, help_text='JSON structuré retourné par le pipeline OCR + Qwen 2.5-VL.', null=True, verbose_name='Données brutes IA (JSONB)')),
                ('extraction_status', models.CharField(blank=True, choices=[('OK', 'Extraction réussie'), ('PARTIAL', 'Extraction partielle'), ('FAILED', 'Extraction échouée')], default='', max_length=10, verbose_name="Qualité d'extraction")),
                ('confidence_score', models.FloatField(blank=True, null=True, verbose_name='Score de confiance (0 → 1)')),
                ('retry_count', models.PositiveSmallIntegerField(default=0, verbose_name='Tentatives')),
                ('error_message', models.TextField(blank=True, default='')),
                ('processed_at', models.DateTimeField(blank=True, null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('number', models.CharField(db_index=True, max_length=64, verbose_name='Numéro')),
                ('supplier_name', models.CharField(blank=True, max_length=255, verbose_name='Fournisseur')),
                ('amount_ht', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, verbose_name='Montant HT')),
                ('tax_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, verbose_name='TVA')),
                ('total_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, verbose_name='Total TTC')),
                ('currency', models.CharField(default='EUR', max_length=3, verbose_name='Devise')),
                ('issue_date', models.DateField(blank=True, null=True, verbose_name="Date d'émission")),
                ('due_date', models.DateField(blank=True, null=True, verbose_name="Date d'échéance")),
                ('uploaded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Téléversé par')),
            ],
            options={
                'verbose_name': 'Facture',
                'verbose_name_plural': 'Factures',
                'ordering': ['-uploaded_at'],
                'abstract': False,
                'indexes': [models.Index(fields=['status', '-uploaded_at'], name='invoice_status_date_idx')],
            },
        ),
        migrations.CreateModel(
            name='Quote',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('original_file', models.FileField(help_text='Image (JPEG/PNG) ou PDF, tel que reçu via la PWA ou le watcher.', max_length=255, upload_to=documents.models.document_upload_path, verbose_name='Fichier original')),
                ('source', models.CharField(choices=[('PWA', 'Application mobile'), ('WATCHER', 'Répertoire surveillé')], db_index=True, default='PWA', max_length=20, verbose_name="Canal d'ingestion")),
                ('uploaded_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('status', django_fsm.fields.FSMField(choices=[('PENDING', 'En attente'), ('PROCESSING', 'Traitement en cours'), ('SUBMITTED', 'À vérifier'), ('VERIFIED', 'Validé'), ('REJECTED', 'Rejeté')], db_index=True, default='PENDING', max_length=20, protected=True, verbose_name='Statut')),
                ('raw_json_data', models.JSONField(blank=True, default=dict, help_text='JSON structuré retourné par le pipeline OCR + Qwen 2.5-VL.', null=True, verbose_name='Données brutes IA (JSONB)')),
                ('extraction_status', models.CharField(blank=True, choices=[('OK', 'Extraction réussie'), ('PARTIAL', 'Extraction partielle'), ('FAILED', 'Extraction échouée')], default='', max_length=10, verbose_name="Qualité d'extraction")),
                ('confidence_score', models.FloatField(blank=True, null=True, verbose_name='Score de confiance (0 → 1)')),
                ('retry_count', models.PositiveSmallIntegerField(default=0, verbose_name='Tentatives')),
                ('error_message', models.TextField(blank=True, default='')),
                ('processed_at', models.DateTimeField(blank=True, null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('number', models.CharField(db_index=True, max_length=64, verbose_name='Numéro')),
                ('client_name', models.CharField(blank=True, max_length=255, verbose_name='Client')),
                ('total_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True, verbose_name='Montant TTC')),
                ('currency', models.CharField(default='EUR', max_length=3, verbose_name='Devise')),
                ('valid_until', models.DateField(blank=True, null=True, verbose_name="Valide jusqu'au")),
                ('uploaded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Téléversé par')),
            ],
            options={
                'verbose_name': 'Devis',
                'verbose_name_plural': 'Devis',
                'ordering': ['-uploaded_at'],
                'abstract': False,
                'indexes': [models.Index(fields=['status', '-uploaded_at'], name='quote_status_date_idx')],
            },
        ),
        # Index GIN sur les données extraites (JSONB) : accélère les requêtes
        # du type raw_json_data__issuer__name=... côté reporting.
        # Placé APRÈS les CreateModel : les tables doivent exister.
        # `AddIndexConcurrently` exigerait ATOMIC=False et bloquerait les
        # écritures ; il est volontairement écarté du MVP.
        GINIndexIfPostgres(
            sql=[
                "CREATE INDEX IF NOT EXISTS invoice_raw_json_gin ON documents_invoice USING gin (raw_json_data jsonb_path_ops);",
                "CREATE INDEX IF NOT EXISTS quote_raw_json_gin ON documents_quote USING gin (raw_json_data jsonb_path_ops);",
                "CREATE INDEX IF NOT EXISTS deliverynote_raw_json_gin ON documents_deliverynote USING gin (raw_json_data jsonb_path_ops);",
            ],
            reverse_sql=[
                "DROP INDEX IF EXISTS invoice_raw_json_gin;",
                "DROP INDEX IF EXISTS quote_raw_json_gin;",
                "DROP INDEX IF EXISTS deliverynote_raw_json_gin;",
            ],
        ),
    ]
