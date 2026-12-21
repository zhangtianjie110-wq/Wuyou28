"""Bot API notification transport. No polling, webhook, or betting transport."""
import json
import secrets
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def send_notification(token, chat_id, text):
    if getattr(text, 'image_fields', None):
        from .notification_image import render_notice
        photo = render_notice(text.image_fields)
        boundary = 'wuyou28-' + secrets.token_hex(16)
        body = ('--'+boundary+'\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n'+str(chat_id)+'\r\n'
            '--'+boundary+'\r\nContent-Disposition: form-data; name="photo"; filename="notice.png"\r\n'
            'Content-Type: image/png\r\n\r\n').encode() + photo + ('\r\n--'+boundary+'--\r\n').encode()
        request = Request('https://api.telegram.org/bot' + token + '/sendPhoto', data=body,
                          headers={'Content-Type': 'multipart/form-data; boundary='+boundary})
    else:
        payload = {'chat_id': chat_id, 'text': text,
                   'link_preview_options': {'is_disabled': True}}
        request = Request('https://api.telegram.org/bot' + token + '/sendMessage',
                          data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            result = json.loads(response.read(131072))
        if result.get('ok') is True and type(result.get('result', {}).get('message_id')) is int:
            return 'sent', 0
        return 'uncertain', 0
    except HTTPError as error:
        code = error.code
        retry = 60
        if code == 429:
            try:
                value = json.loads(error.read(131072)).get('parameters', {}).get('retry_after')
                if type(value) is int:
                    retry = max(1, min(value, 86400))
            except Exception:
                pass
        error.close()
        if code == 429:
            return 'rate_limited', retry
        if code == 403:
            return 'blocked', 0
        if code == 401:
            return 'invalid_token', 0
        if code in (400, 404):
            return 'rejected', 0
        return 'uncertain', 0
    except Exception:
        # Exception URLs may contain tokens. A timeout may follow a successful
        # delivery, so never blindly resend or print the exception/body.
        return 'uncertain', 0
