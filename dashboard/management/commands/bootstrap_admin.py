import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create the first administrator from installer-provided environment variables."

    def handle(self, *args, **options):
        user_model = get_user_model()
        if user_model.objects.filter(is_superuser=True).exists():
            return

        email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "").strip()
        password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", "")
        if not email or not password:
            raise CommandError("Set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD for first setup.")
        if len(password) < 16:
            raise CommandError("The initial administrator password must contain at least 16 characters.")
        user_model.objects.create_superuser(username=email, email=email, password=password)
        self.stdout.write(self.style.SUCCESS("Initial administrator created."))
