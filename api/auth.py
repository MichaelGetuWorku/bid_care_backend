import hmac

from django.conf import settings
from ninja.security import HttpBearer


class BotApiKey(HttpBearer):
    """Requests must send:  Authorization: Bearer <BOT_API_KEY>"""

    def authenticate(self, request, token):
        expected = settings.BOT_API_KEY
        if expected and hmac.compare_digest(token.encode(), expected.encode()):
            return "bot"
        return None  # -> 401
