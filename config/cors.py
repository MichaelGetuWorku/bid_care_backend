"""Lets the addisbeauty website (another address) call /api/v1/web/ from the browser.

Only the origins listed in WEB_ORIGINS are allowed, and only for the website endpoints: the bot's
endpoints stay closed to browsers."""
from django.conf import settings
from django.http import HttpResponse

PREFIX = "/api/v1/web/"


class WebCorsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        origin = request.headers.get("Origin", "")
        allowed = request.path.startswith(PREFIX) and origin in settings.WEB_ORIGINS
        if allowed and request.method == "OPTIONS":  # the browser's "may I?" check
            response = HttpResponse(status=204)
        else:
            response = self.get_response(request)
        if allowed:
            response["Access-Control-Allow-Origin"] = origin
            response["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response["Access-Control-Max-Age"] = "600"
            response["Vary"] = "Origin"
        return response
