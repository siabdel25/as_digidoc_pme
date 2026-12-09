"""
`manage.py demo_company` — installe le jeu de démonstration « PME fictive ».

Ce que fait la commande, dans l'ordre :
  1. génère DÉTERMINISTIQUEMENT ~180 documents (6 mois) via `documents.demo_dataset` ;
  2. rend un justificatif PNG fictif par document (en-tête, lignes, filigrane FICTIF,
     tampon) et l'écrit dans le réseau de démonstration ;
  3. crée les documents en base en rejouant la MACHINE À ÉTATS
     (process -> submit -> verify / reject), sans passer par le pipeline IA simulé : les
     champs métier viennent de la vérité terrain (`DemoDoc.ground_truth`) ;
  4. dépose le jeu dans le File Watcher (`/data/inbox`) pour démontrer
     l'ingestion automatique -> file `NORMAL_PRIORITY` ;
  5. écrit le MANIFESTE (vérité terrain + étiquettes de cas limites) dans
     `DEMO_DATASET_DIR` (volume monté sur l'hôte).

Exemples :
    python manage.py demo_company                        # jeu complet (~180 docs)
    python manage.py demo_company --scenario watcher     # 12 fichiers dans le watcher
    python manage.py demo_company --scenario pending     # 10 documents sur tous les états
    python manage.py demo_company --seed autre --reset   # régénère un autre jeu
    python manage.py demo_company --audit-only           # score mesuré vs vérité terrain

Idempotent : relancer remplace le jeu précédent (supprimé via le `DemoDataset`),
sans toucher aux documents réels ni laisser de doublons.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from documents import demo_dataset
from documents.demo_dataset import (
    DemoDoc,
    build_dataset,
    dataset_summary,
    is_watcher_document,
    received_date,
    watcher_documents,
)
from documents.models import (
    DeliveryNote,
    DemoDataset,
    DocumentLineItem,
    DocumentStatusLog,
    Invoice,
    Quote,
)
from documents.png import document_title, render_document
from documents.services import create_document_from_upload
from documents.tasks import _apply_payload_to_instance

MODELS = {"invoice": Invoice, "quote": Quote, "delivery_note": DeliveryNote}

SCENARIOS = {
    "full": "jeu complet (~180 docs) + 12 fichiers déposés dans le File Watcher",
    "dataset": "jeu complet en base, sans dépôt dans le File Watcher",
    "watcher": "uniquement 12 fichiers déposés dans le File Watcher (file NORMAL_PRIORITY)",
    "pending": "10 documents étiquetés sur TOUS les états (démo de la FSM)",
}

STAMP = {"VERIFIED": "VERIFIE", "REJECTED": "REFUSE", "quote": "DEVIS", "delivery_note": "LIVRE"}

#: Nom du modèle concret -> clé API (`deliverynote` -> `delivery_note`).
API_TYPE_BY_MODEL = {"invoice": "invoice", "quote": "quote", "deliverynote": "delivery_note"}


class Command(BaseCommand):
    help = "Installe le jeu de démonstration PME fictive (documents + images + watcher + manifeste)."

    def add_arguments(self, parser):
        parser.add_argument("--seed", default="digidoc-demo",
                            help="Graine du générateur (jeu déterministe).")
        parser.add_argument("--months", type=int, default=6,
                            help="Nombre de mois civils complets (défaut : 6).")
        parser.add_argument("--scenario", default="full", choices=sorted(SCENARIOS),
                            help=" | ".join(f"{k}: {v}" for k, v in SCENARIOS.items()))
        parser.add_argument("--watcher-count", type=int, default=12,
                            help="Nombre de fichiers déposés dans le File Watcher.")
        parser.add_argument("--reset", action="store_true",
                            help="Efface le jeu précédent avant de générer.")
        parser.add_argument("--clean", action="store_true",
                            help="Supprime le jeu de démonstration sans le régénérer.")
        parser.add_argument("--audit-only", action="store_true",
                            help="Ne génère rien : compare la base à la vérité terrain.")
        parser.add_argument("--output-dir", default=None,
                            help="Dossier du jeu de fichiers (défaut : DEMO_DATASET_DIR).")

    # ------------------------------------------------------------------
    def handle(self, *args, **options):
        if options["audit_only"]:
            return self.audit()

        if options["clean"]:
            self._clear_watcher_artifacts()
            removed = self._purge(any_seed=True)
            self.stdout.write(self.style.WARNING(f"{removed} document(s) de démonstration supprimé(s)."))
            return

        scenario = options["scenario"]
        output_dir = Path(options["output_dir"] or settings.DEMO_DATASET_DIR)
        docs = build_dataset(seed=options["seed"], months=options["months"])
        if not docs:
            raise CommandError("Jeu vide : vérifiez --months.")

        manifest = {
            "schema_version": "2.0",
            "demo": True,
            "notice": "Jeu de données FICTIF — aucune donnée réelle de client ou de fournisseur.",
            "company": demo_dataset.COMPANY,
            "generator": {"seed": options["seed"], "months": options["months"], "scenario": scenario},
            "generated_at": timezone.now().isoformat(),
            "summary": dataset_summary(docs),
            "watcher_files": [],
            "documents": [],
        }
        self._clear_rendered_documents(output_dir)
        self._clear_watcher_artifacts()

        if scenario in ("full", "dataset", "pending"):
            # Purge de l'ancien jeu + création du nouveau : UN SEUL commit. Si la
            # génération échoue, l'ancien jeu est restauré (pas de démo cassée).
            with transaction.atomic():
                removed = self._purge(any_seed=options["reset"], seed=options["seed"])
                if removed:
                    self.stdout.write(f"Jeu précédent remplacé : {removed} document(s) supprimé(s).")
                dataset = DemoDataset.objects.create(
                    company_name=demo_dataset.COMPANY["name"],
                    seed=options["seed"],
                    scenario=scenario,
                    reference_date=timezone.localdate(),
                )
                in_db = self._materialize(docs, output_dir, manifest, options["seed"], scenario)
                dataset.document_count = in_db
                dataset.save(update_fields=["document_count"])
            self.stdout.write(self.style.SUCCESS(
                f"{in_db} document(s) créés en base (états rejoués via la FSM)."
            ))
            # Sans watcher : le manifeste ne décrit que ce qui est en base.
            manifest["summary"]["total"] = len(manifest["documents"])
            manifest["summary"]["by_status"] = dict(
                Counter(entry["expected_status"] for entry in manifest["documents"])
            )
            manifest["summary"]["by_type"] = dict(
                Counter(entry["document_type"] for entry in manifest["documents"])
            )

        output_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = output_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        # Dépôt dans le File Watcher APRÈS la création en base : l'image est
        # identique octet pour octet (rendu déterministe), le watcher la
        # reconnaît comme doublon -> démo « le même document arrive aussi par
        # scanner/e-mail » sans créer de copie en base.
        if scenario in ("full", "watcher"):
            dropped = self._drop_in_watcher(output_dir, manifest, options["watcher_count"])
            manifest["watcher_files"] = dropped
            self.stdout.write(self.style.SUCCESS(
                f"{len(dropped)} fichier(s) déposés dans le File Watcher ({settings.WATCH_INBOX_DIR})."
            ))

        # Manifeste final (après mise à jour des compteurs du watcher).
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        self._write_checksum(output_dir)
        self._write_readme(output_dir, manifest)

        summary = manifest["summary"]
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(f"Société fictive : {demo_dataset.COMPANY['name']}"))
        self.stdout.write(f"  Documents   : {summary['total']}  {summary.get('by_type')}")
        self.stdout.write(f"  Statuts     : {summary['by_status']}")
        self.stdout.write(f"  Cas limites : {len(summary['cases'])} étiquettes")
        self.stdout.write(f"  Manifeste   : {manifest_path}")
        self.stdout.write("")
        self.stdout.write(self.style.NOTICE(
            "Watcher : les fichiers déposés sont traités sous ~30 s (worker NORMAL_PRIORITY). "
            "Vérifier avec : docker compose logs -f celery-worker-normal"
        ))

    @staticmethod
    @staticmethod
    def _clear_watcher_artifacts() -> None:
        """Vide l'inbox du watcher (fichiers + scénarios) : relance propre."""
        import shutil

        inbox = Path(settings.WATCH_INBOX_DIR)
        if not inbox.exists():
            return
        for item in inbox.iterdir():
            if item.is_file():
                item.unlink()
            elif item.name in ("processed", "failed"):
                shutil.rmtree(item, ignore_errors=True)

    @staticmethod
    def _clear_rendered_documents(output_dir: Path) -> None:
        """Supprime les PNG du jeu précédent (manifeste et README sont réécrits)."""
        import shutil

        docs_dir = output_dir / "documents"
        if docs_dir.exists():
            shutil.rmtree(docs_dir)

    # ------------------------------------------------------------------
    # Purge idempotente
    # ------------------------------------------------------------------
    def _purge(self, *, seed: str | None = None, any_seed: bool = False) -> int:
        """Supprime les documents d'un jeu précédent (fichiers média inclus)."""
        query = DemoDataset.objects.all()
        if not any_seed:
            query = query.filter(seed=seed)
        datasets = list(query)
        removed = 0
        for dataset in datasets:
            for model in MODELS.values():
                # Recherche JSON indexée sur `raw_json_data->>'demo_seed'`.
                for doc in model.objects.filter(raw_json_data__demo_seed=dataset.seed):
                    doc.original_file.delete(save=False)
                    doc.delete()
                    removed += 1
                # Copies créées par le File Watcher sur la base de fichiers de
                # démo (`demo_HHMMSS_…` dans /data/inbox) : même origine.
                for doc in model.objects.filter(original_file__contains="/demo_"):
                    doc.original_file.delete(save=False)
                    doc.delete()
                    removed += 1
            dataset.delete()
        return removed

    # ------------------------------------------------------------------
    # Matérialisation en base
    # ------------------------------------------------------------------
    def _render(self, doc: DemoDoc) -> tuple[bytes, str]:
        """Justificatif PNG fictif (tampon selon l'état, filigrane FICTIF)."""
        stamp = STAMP.get(doc.expected_status) or STAMP.get(doc.document_type)
        if doc.document_type == "delivery_note" and doc.expected_status == "VERIFIED":
            stamp = "LIVRE"
        png = render_document(
            document_type=doc.document_type,
            number=doc.number,
            issuer=doc.partner.name,
            recipient=demo_dataset.COMPANY["name"],
            date_label=f"{doc.issue_date:%d/%m/%Y}",
            total_label=f"{doc.total_amount:,.2f} {doc.currency}".replace(",", " "),
            stamp=stamp,
            seed=f"{doc.number}-{doc.seq}",
        )
        return png, doc.filename

    @staticmethod
    def _render_title(doc: DemoDoc) -> str:
        """Titre interne du PNG (doit rester identique à celui de `_render`)."""
        return document_title(
            number=doc.number,
            issuer=doc.partner.name,
            date_label=f"{doc.issue_date:%d/%m/%Y}",
            total_label=f"{doc.total_amount:,.2f} {doc.currency}".replace(",", " "),
        )

    def _materialize(self, docs: list[DemoDoc], output_dir: Path,
                     manifest: dict, seed: str, scenario: str) -> int:
        created = 0
        if scenario == "pending":
            # Échantillon : 2-3 documents par état, tous types confondus.
            docs = self._select_pending_sample(docs)

        for doc in docs:
            png, filename = self._render(doc)
            images_dir = output_dir / "documents" / f"{doc.issue_date:%Y-%m}"
            images_dir.mkdir(parents=True, exist_ok=True)
            (images_dir / filename).write_bytes(png)

            payload = doc.ground_truth
            payload["_meta"] = {
                "engine": "demo-dataset",
                "vlm_model": "Qwen2.5-VL-7B-Instruct",
                "demo_seed": seed,
                "demo_notice": "Données fictives — fixture de démonstration.",
            }
            payload["demo_seed"] = seed
            # Savepoint par document : un problème ponctuel ne fait pas échouer
            # le reste du jeu (seuls les documents créés sont listés).
            with transaction.atomic():
                source = "WATCHER" if is_watcher_document(doc) else "PWA"
                instance = create_document_from_upload(
                    uploaded_file=ContentFile(png, name=filename),
                    source=source,
                    document_type=doc.document_type,
                )
                # Champs métier + save() AVANT toute transition : même un
                # document laissé PENDING doit être complet en base.
                self._apply_ground_truth(instance, doc, payload)
                status_log = self._replay_fsm(instance, doc.expected_status, doc)
                self._replay_lines(instance, doc)

            created += 1
            manifest["documents"].append(
                {
                    "id": instance.pk,
                    "seq": doc.seq,
                    "document_type": doc.document_type,
                    "invoice_kind": doc.invoice_kind,
                    "status": instance.status,
                    "expected_status": doc.expected_status,
                    "file": str((images_dir / filename).relative_to(output_dir)),
                    "rendered_name": filename,
                    "sha256": hashlib.sha256(png).hexdigest(),
                    "render_title": self._render_title(doc),
                    "confidence": doc.expected_confidence,
                    "source": source,
                    "partner": {"name": doc.partner.name, "city": doc.partner.city},
                    "ground_truth": doc.ground_truth,
                    "missing_fields": doc.missing_fields,
                    "tags": doc.tags,
                    "links": doc.links,
                    "status_history": status_log,
                }
            )
        return created

    @staticmethod
    def _select_pending_sample(docs: list[DemoDoc]) -> list[DemoDoc]:
        """Un échantillon couvrant chaque état : 3 docs par statut (types variés)."""
        chosen: list[DemoDoc] = []
        for status in ("PENDING", "PROCESSING", "SUBMITTED", "VERIFIED", "REJECTED"):
            for doc_type in ("invoice", "quote", "delivery_note"):
                candidate = next(
                    (d for d in docs if d.expected_status == status and d.document_type == doc_type
                     and d not in chosen), None,
                )
                if candidate:
                    chosen.append(candidate)
        return chosen

    @staticmethod
    def _apply_ground_truth(instance, doc: DemoDoc, payload: dict) -> None:
        """Copie la vérité terrain dans les colonnes métier (pas via l'IA simulée)."""
        instance.raw_json_data = payload
        instance.confidence_score = doc.expected_confidence
        instance.extraction_status = "OK" if doc.expected_confidence >= 0.8 else "PARTIAL"
        instance.retry_count = 1 if doc.expected_status == "PENDING" else 0
        _apply_payload_to_instance(instance, payload)
        if instance.number in ("", "EN-ATTENTE"):
            instance.number = doc.number  # la vérité terrain prime sur le défaut
        instance.save()

    @staticmethod
    def _replay_fsm(instance, target: str, doc: DemoDoc) -> list[dict]:
        """
        Rejoue PENDING -> PROCESSING -> SUBMITTED -> VERIFIED|REJECTED.

        Chaque transition est une VRAIE transition django-fsm : son `self.save()`
        est intercepté par `FSMFieldMixin` (seul `status` est écrit) et le signal
        `post_transition` alimente le journal d'audit, exactement comme en prod.
        """
        model = type(instance)

        def _take(actor: str):
            # django-fsm 5 : recharger l'instance entre deux transitions d'un
            # même cycle (sinon AttributeError sur le champ protégé).
            obj = model.objects.get(pk=instance.pk)
            obj._fsm_actor = actor
            return obj

        now = timezone.now()
        received_day = received_date(doc, timezone.localdate())
        received = min(
            timezone.make_aware(
                timezone.datetime(received_day.year, received_day.month, received_day.day, 9, 12)
            ),
            now - timezone.timedelta(minutes=10),
        )
        processed = min(received + timezone.timedelta(minutes=3), now)
        decided = min(processed + timezone.timedelta(hours=5), now) if target in ("VERIFIED", "REJECTED") else None

        history = [{"status": "PENDING", "at": received.isoformat(), "actor": "watcher:demo"}]
        if target == "PENDING":
            _backdate_upload(instance, received)
            _backdate_history(instance, received)
            return history

        obj = _take("celery:high@demo")
        obj.process()
        obj.save()
        history.append({"status": "PROCESSING", "at": processed.isoformat(), "actor": "celery:high@demo"})
        if target == "PROCESSING":
            _backdate_upload(instance, received)
            _backdate_history(instance, received)
            return history

        obj = _take("celery:high@demo")
        obj.submit()
        obj.save()
        history.append({"status": "SUBMITTED", "at": (processed + timezone.timedelta(minutes=1)).isoformat(),
                        "actor": "celery:high@demo"})
        if target == "SUBMITTED":
            _backdate_upload(instance, received)
            _backdate_history(instance, received)
            return history

        obj = _take("user:marie.dupont")
        if target == "VERIFIED":
            obj.verify()
        else:
            obj.last_transition_reason = (
                "Doublon détecté" if "doublon" in doc.tags else "Justificatif illisible / données incohérentes"
            )
            obj.reject()
        obj.save()
        history.append({"status": target, "at": decided.isoformat(), "actor": "user:marie.dupont"})

        _backdate_upload(instance, received)
        _backdate_history(instance, received)
        return history

    @staticmethod
    def _replay_lines(instance, doc: DemoDoc) -> None:
        content_type = ContentType.objects.get_for_model(instance.__class__)
        DocumentLineItem.objects.filter(content_type=content_type, object_id=instance.pk).delete()
        if doc.document_type == "delivery_note":
            return  # un BL n'a pas de prix unitaire côté vérité terrain
        DocumentLineItem.objects.bulk_create([
            DocumentLineItem(
                content_type=content_type, object_id=instance.pk, position=index,
                description=line.description, quantity=line.quantity,
                unit_price=line.unit_price, tax_rate=line.vat_rate,
            )
            for index, line in enumerate(doc.lines)
        ])

    # ------------------------------------------------------------------
    # File Watcher
    # ------------------------------------------------------------------
    def _drop_in_watcher(self, output_dir: Path, manifest: dict, count: int) -> list[str]:
        """
        Dépose `count` justificatifs fictifs dans le répertoire surveillé.

        Principe : on COPIE les octets exacts des PNG déjà générés par le jeu
        (source de vérité = `output_dir`), et JAMAIS un rendu refait à la volée
        du côté watcher. Ainsi le SHA-256 est strictement identique à celui du
        fichier stocké par Django, et le File Watcher le reconnaît comme
        doublon → zéro document en double : démo « le même document arrive
        aussi par scanner / e-mail / boîte partagée ».
        """
        inbox = Path(settings.WATCH_INBOX_DIR)
        inbox.mkdir(parents=True, exist_ok=True)

        # Sélection STABLE du canal File Watcher (rejouable à l'identique).
        # Les octets copiés sont ceux des PNG effectivement générés + stockés
        # (liste des documents créés) : le SHA-256 est strictement identique,
        # le watcher les reconnaît comme doublons et n'en crée pas de copie.
        generator = manifest["generator"]
        docs = build_dataset(seed=generator["seed"], months=generator["months"])
        candidates = watcher_documents(docs, count)
        generated = {entry["sha256"]: entry for entry in manifest.get("documents", [])}

        stamp = timezone.now().strftime("%H%M%S")
        written: list[str] = []
        dropped_entries = []
        for doc in candidates:
            # On ne dépose que les fichiers dont le SHA-256 est EXACTEMENT celui
            # d'un document créé en base (sinon le watcher créerait un doublon).
            source_file = output_dir / "documents" / f"{doc.issue_date:%Y-%m}" / doc.filename
            if not source_file.exists():
                continue
            digest = hashlib.sha256(source_file.read_bytes()).hexdigest()
            entry = generated.get(digest)
            if entry is None:
                continue
            target = inbox / f"demo_{stamp}_{source_file.name}"
            if target.exists():
                continue
            target.write_bytes(source_file.read_bytes())
            old = (timezone.now() - timezone.timedelta(hours=1)).timestamp()
            os.utime(target, (old, old))  # âge : 1 h > seuil du watcher
            written.append(target.name)
            dropped_entries.append(entry)
            if len(written) >= count:
                break
        # Le watcher les reconnaîtra comme déjà vus (pas de copie en base).
        self._sync_watcher_memory(dropped_entries)
        return written

    @staticmethod
    def _write_checksum(output_dir: Path) -> None:
        """`checksum.txt` : SHA-256 de chaque fichier du jeu (intégrité/citation)."""
        lines = []
        for path in sorted(output_dir.rglob("*")):
            if path.is_file() and path.name not in ("checksum.txt",):
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                lines.append(f"{digest}  {path.relative_to(output_dir)}")
        (output_dir / "checksum.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------
    # Audit / manifeste
    # ------------------------------------------------------------------
    @staticmethod
    def _sync_watcher_memory(entries: list[dict]) -> int:
        """
        Mémorise les documents déposés dans le File Watcher (`WatcherRecord`).

        Le watcher dédoublonne par SHA-256 : sans cette mémoire, le contenu
        déjà stocké en base serait ré-ingéré en copie dès que le fichier est
        déposé. On enregistre donc le hash des fichiers déposés, exactement
        comme si le watcher les avait déjà vus — c'est fidèle au comportement
        réel et évite les doublons de la démo.
        """
        from documents.models import WatcherRecord

        created = 0
        for entry in entries:
            WatcherRecord.objects.get_or_create(
                sha256=entry["sha256"],
                defaults={
                    "filename": entry["rendered_name"],
                    "document_type": entry["document_type"],
                    "document_pk": entry["id"],
                },
            )
            created += 1
        return created

    def audit(self) -> None:
        """
        Compare les documents en base à la vérité terrain du manifeste :
        statut attendu vs réel, type ICP (document_type), montant TTC.
        À lancer après `demo_company` pour verrouiller la démo (et servir de
        test d'intégration : `pytest documents/tests/test_demo_dataset.py`).
        """
        manifest_path = Path(settings.DEMO_DATASET_DIR) / "manifest.json"
        if not manifest_path.exists():
            raise CommandError(f"Manifeste introuvable : {manifest_path} (lancer demo_company d'abord).")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        checks = Counter()
        mismatches = []
        for entry in manifest["documents"]:
            model = MODELS[entry["document_type"]]
            instance = model.objects.filter(pk=entry["id"]).first()
            if instance is None:
                checks["absent"] += 1
                mismatches.append({"id": entry["id"], "check": "absent"})
                continue
            checks["present"] += 1
            if instance.status != entry["expected_status"]:
                checks["statut"] += 1
                mismatches.append({"id": entry["id"], "attendu": entry["expected_status"], "reel": instance.status})
            # `instance.document_type` = nom du modèle concret (`deliverynote`) ;
            # la vérité terrain utilise la clé API (`delivery_note`).
            if API_TYPE_BY_MODEL.get(instance.document_type) != entry["document_type"]:
                checks["type"] += 1
                mismatches.append({"id": entry["id"], "type_attendu": entry["document_type"],
                                   "type_reel": instance.document_type})
            # Montant TTC : absent pour un bon de livraison (pas de prix côté BL)
            expected_total = entry["ground_truth"]["totals"]["total_ttc"]
            actual_total = (
                None if getattr(instance, "total_amount", None) is None
                else f"{instance.total_amount:.2f}"
            )
            compare_total = entry["document_type"] != "delivery_note"
            if compare_total and actual_total != expected_total:
                checks["montant"] += 1
                mismatches.append({"id": entry["id"], "ttc_attendu": expected_total, "ttc_reel": actual_total})

        self.stdout.write(self.style.MIGRATE_HEADING("Audit du jeu de démonstration"))
        self.stdout.write(f"  Documents dans le manifeste : {len(manifest['documents'])}")
        for key, value in sorted(checks.items()):
            self.stdout.write(f"  {key:<10}: {value}")
        if mismatches:
            self.stdout.write(self.style.ERROR(f"  {len(mismatches)} écart(s) — exemples :"))
            for item in mismatches[:10]:
                self.stdout.write(f"    - {item}")
            raise CommandError("Audit terminé : écarts détectés.")
        self.stdout.write(self.style.SUCCESS("  ✅ 100 % des documents conformes à la vérité terrain."))

    def _write_readme(self, output_dir: Path, manifest: dict) -> None:
        summary = manifest["summary"]
        lines = [
            "# Jeu de démonstration — PME fictive",
            "",
            "> Données **fictives** générées par `manage.py demo_company`.",
            "> Aucune donnée réelle de client, fournisseur ou salarié.",
            "",
            f"**Société :** {summary['company']} — {demo_dataset.COMPANY['trade']}",
            "",
            f"- {summary['total']} documents : {summary['by_type']}",
            f"- factures fournisseurs {summary['by_invoice_kind'].get('supplier', 0)} · "
            f"factures clients {summary['by_invoice_kind'].get('customer', 0)}",
            f"- statuts : {summary['by_status']}",
            "",
            "## Contenu du dossier",
            "",
            "```",
            "manifest.json        vérité terrain complète (un objet par document)",
            "checksum.txt         empreintes SHA-256 (contrôle d'intégrité)",
            "images/continued      justificatifs PNG (en-tête, lignes, filigrane FICTIF)",
            "README.md            ce fichier",
            "```",
            "",
            "## Cas limites volontairement inclus",
            "",
        ]
        for case, count in summary["cases"].items():
            lines.append(f"- `{case}` : {count}")
        lines += [
            "",
            "## Utilisation",
            "",
            "```python",
            "import json",
            "manifest = json.load(open('manifest.json'))",
            "doc = manifest['documents'][0]",
            "print(doc['ground_truth']['totals']['total_ttc'], doc['expected_status'])",
            "```",
            "",
            "Les statuts `PENDING` / `PROCESSING` des documents déposés dans le File",
            "Watcher seront recalculés par Celery peu après la génération.",
            "",
        ]
        (output_dir / "README.md").write_text("\n".join(lines), encoding="utf-8")


def _backdate_upload(instance, when) -> None:
    """Remet `uploaded_at` dans le passé (auto_now_add ignore l'affectation)."""
    instance.__class__.objects.filter(pk=instance.pk).update(uploaded_at=when)


def _backdate_history(instance, when) -> None:
    """Aligne l'horodatage du journal d'audit sur la date du document."""
    content_type = ContentType.objects.get_for_model(instance.__class__)
    logs = DocumentStatusLog.objects.filter(content_type=content_type, object_id=instance.pk).order_by("created_at")
    if not logs.exists():
        return
    start = when
    for index, log in enumerate(logs):
        DocumentStatusLog.objects.filter(pk=log.pk).update(created_at=start + timezone.timedelta(minutes=index * 7))
