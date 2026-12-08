import json
from urllib.request import HTTPRedirectHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def read_body(request):
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        return response.read()


def read_json(request):
    return json.loads(read_body(request))
