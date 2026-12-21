"""Send only to the explicitly configured Discord webhook, never log its URL."""
import hashlib
import json
import os
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler

# Fingerprint of the designated webhook's numeric ID only, not its token.
DESTINATION = "5fc7a08f37f190fdb2f8d33524fc2eaf8ad3f76df08b6af19e455fdd39d52d28"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def target():
    url = (os.getenv('DOJI_DISCORD_WEBHOOK') or os.getenv('DISCORD_WEBHOOK') or '').strip().rstrip('/')
    match = re.fullmatch(r'https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/(\d+)/([A-Za-z0-9._-]+)', url)
    if not match or hashlib.sha256(match[1].encode()).hexdigest() != DESTINATION:
        raise RuntimeError('Set DOJI_DISCORD_WEBHOOK in Actions secrets for the designated channel. No message sent.')
    return 'https://discord.com/api/webhooks/' + match[1] + '/' + match[2], match[1]


def invoke(message=None):
    url, expected_id = target()
    data = None
    if message is not None:
        if not message or len(message.encode('utf-16-le')) > 3950:
            raise ValueError('Invalid Discord message length')
        url += '?wait=true'
        data = json.dumps({'content': message, 'allowed_mentions': {'parse': []}}).encode()
    for attempt in range(3):
        code = 'network'
        try:
            req = Request(url, data=data, headers={'Content-Type': 'application/json', 'User-Agent': 'Doji500/1.0'})
            with build_opener(NoRedirect()).open(req, timeout=25) as response:
                item = json.load(response)
            if str(item.get('id' if message is None else 'webhook_id')) == expected_id:
                return
            code = 'unconfirmed'
        except HTTPError as exc:
            code = exc.code
            if code == 429 and attempt < 2:
                try:
                    delay = float(json.load(exc).get('retry_after', 3))
                except Exception:
                    delay = 3
                time.sleep(min(max(delay, 1), 90) + 1)
                continue
        except Exception:
            pass
        raise RuntimeError('Discord did not confirm the request (' + str(code) + ').') from None


if __name__ == '__main__':
    if sys.argv[1:] != ['check']:
        sys.exit('Use check for a read-only destination check.')
    try:
        invoke()
        print('Discord destination verified. No messages sent.')
    except RuntimeError as error:
        sys.exit(str(error))
