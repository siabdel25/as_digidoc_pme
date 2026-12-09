# Backend — Digidoc PME

Django 6 + DRF + Celery (2 files) + PostgreSQL. Le détail d'architecture est
dans le [README principal](../README.md).

## Endpoints principaux

```python
# config/urls.py  ->  /api/
POST   /api/documents/upload/            # { file, source, document_type } -> 201
GET    /api/documents/                   # ?status=&type=&source=&date_from=&date_to=&search=&page=
GET    /api/documents/stats/             # compteurs du dashboard
GET    /api/documents/choices/           # libellés (statuts, types, sources)
GET    /api/documents/<slug>/<id>/       # invoice | quote | delivery-note
POST   /api/documents/<slug>/<id>/transition/   # {"action": "verify" | "reject", "reason": "..."}
```

## Commandes utiles

```bash
python manage.py migrate
python manage.py seed_demo --count 20           # données de démonstration
python manage.py watch_inbox --once             # un balayage du répertoire surveillé
python manage.py graph_transitions <Model>   # diagramme FSM (nécessite pip install graphviz)
celery -A config worker -Q HIGH_PRIORITY -n high@%h -c 4
celery -A config worker -Q NORMAL_PRIORITY -n normal@%h -c 2
python -m pytest                                # tests
```
