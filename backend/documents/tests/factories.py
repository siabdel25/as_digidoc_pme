"""Fabriques minimalistes (pas de factory_boy : le MVP reste léger)."""

import hashlib

from django.core.files.base import ContentFile

from documents.services import create_document_from_upload

#: PNG 1×1 valide, avec des magic bytes corrects.
TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000d49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)


def png_bytes(seed: str = "a") -> bytes:
    """
    Retourne les magic bytes PNG suivis du seed : le pipeline MOCK lit tout le
    fichier pour calculer son hash, donc deux seeds = deux extractions distinctes.
    """
    return TINY_PNG + hashlib.sha256(seed.encode()).digest()


def make_upload(**kwargs):
    name = kwargs.pop("name", "facture.png")
    data = kwargs.pop("data", None) or png_bytes(name)
    return ContentFile(data, name=name)


def make_document(document_type: str = "invoice", source: str = "PWA", seed: str = ""):
    return create_document_from_upload(
        uploaded_file=make_upload(
            name=f"{document_type or 'doc'}_{seed or 'x'}.png",
            data=png_bytes(seed or document_type),
        ),
        source=source,
        document_type=document_type,
    )


def realize(document):
    """
    Recharge un document depuis la base, comme le ferait un consommateur externe.

    django-fsm 5 protège le champ `status` (`protected=True`) : une instance qui
    a déjà subi une transition (et été sauvegardée) ne peut pas en subir une
    seconde sans repasser par un appel `get()` — c'est le comportement voulu.
    """
    return document.reload()
