from django.db import models


class Language(models.TextChoices):
    ENGLISH = "en", "English"
    AMHARIC = "am", "አማርኛ (Amharic)"


class Customer(models.Model):
    """A person using the Telegram bot. (Admin staff are Django's own users.)"""

    telegram_id = models.BigIntegerField(unique=True, help_text="Telegram user id")
    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=20, unique=True, help_text="International format, e.g. +251911000000")
    username = models.CharField(max_length=64, blank=True, help_text="Telegram @username (without @)")
    language = models.CharField(max_length=2, choices=Language.choices, default=Language.ENGLISH)
    is_blocked = models.BooleanField(default=False, help_text="Blocked customers cannot register or bid")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.name} ({self.phone})"
