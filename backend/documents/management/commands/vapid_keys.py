"""
Génère une paire de clés VAPID pour les notifications Web Push.

    python manage.py vapid_keys

Copier les deux lignes affichées dans `.env`, puis recréer les conteneurs.
La clé publique est transmise aux navigateurs (`GET /api/push/config/`) ; la
clé privée signe les envois et ne doit jamais quitter le serveur. Changer de
clés invalide les abonnements existants (les navigateurs se réabonnent).
"""

import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.core.management.base import BaseCommand


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Command(BaseCommand):
    help = "Affiche une nouvelle paire de clés VAPID (VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY)."

    def handle(self, *args, **options):
        key = ec.generate_private_key(ec.SECP256R1())
        private = key.private_numbers().private_value.to_bytes(32, "big")
        public = key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.stdout.write(f"VAPID_PUBLIC_KEY={_b64url(public)}")
        self.stdout.write(f"VAPID_PRIVATE_KEY={_b64url(private)}")
