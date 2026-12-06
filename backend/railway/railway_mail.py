"""Django email backend that sends Plane's emails through an HTTPS email API.

Railway blocks outbound SMTP below the Pro plan, so Plane's SMTP settings
cannot work there. When MAIL_API_KEY is set, plane.settings.railway makes this the
EMAIL_BACKEND: every email Plane sends (invitations, sign-in codes, password
resets, notifications, the God mode test email) goes out over HTTPS instead.

    MAIL_API_KEY    API key of Resend, Postmark, Brevo or SendGrid
    MAIL_PROVIDER   resend, postmark, brevo or sendgrid; guessed from the key
                    when empty (re_..., xkeysib-..., SG...., UUID = Postmark)
    MAIL_FROM       sender, e.g. "Plane <plane@example.com>", on a domain
                    verified with the provider; overrides God mode's sender

Plane builds its SMTP connection with get_connection(host=..., port=...);
those arguments are accepted and ignored here.
"""

import base64
import json
import logging
import os
import re
import urllib.error
import urllib.request
from email.utils import formataddr, getaddresses, parseaddr

from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger("plane.worker")

PROVIDERS = ("resend", "postmark", "brevo", "sendgrid")
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)


class EmailApiError(Exception):
    pass


def detect_provider(api_key, configured=""):
    configured = (configured or "").strip().lower()
    if configured:
        if configured not in PROVIDERS:
            raise EmailApiError(f"MAIL_PROVIDER must be one of {', '.join(PROVIDERS)}, not '{configured}'")
        return configured
    key = (api_key or "").strip()
    if key.startswith("re_"):
        return "resend"
    if key.startswith("xkeysib-"):
        return "brevo"
    if key.startswith("SG."):
        return "sendgrid"
    if _UUID_RE.match(key):
        return "postmark"
    raise EmailApiError("cannot tell the email provider from MAIL_API_KEY; set MAIL_PROVIDER")


def _split(address):
    name, email = parseaddr(address or "")
    return name, email


def _addresses(values):
    return [formataddr(pair) if pair[0] else pair[1] for pair in getaddresses(values or []) if pair[1]]


def _bodies(message):
    """Returns (text, html) for an EmailMessage or EmailMultiAlternatives."""
    text, html = None, None
    if message.content_subtype == "html":
        html = message.body
    else:
        text = message.body
    for content, mimetype in getattr(message, "alternatives", []) or []:
        if mimetype == "text/html" and html is None:
            html = content
        elif mimetype == "text/plain" and text is None:
            text = content
    return text, html


def _attachments(message):
    """Yields (filename, base64 content, mimetype) for each attachment."""
    for attachment in message.attachments:
        if isinstance(attachment, tuple) or hasattr(attachment, "filename"):
            filename, content, mimetype = attachment[0], attachment[1], attachment[2]
        else:  # a MIMEBase instance
            filename = attachment.get_filename() or "attachment"
            content = attachment.get_payload(decode=True) or b""
            mimetype = attachment.get_content_type()
        if isinstance(content, str):
            content = content.encode("utf-8")
        yield filename, base64.b64encode(content).decode("ascii"), mimetype or "application/octet-stream"


def build_request(provider, api_key, message, sender):
    """Returns (url, headers, json payload) for one message."""
    text, html = _bodies(message)
    to, cc, bcc = _addresses(message.to), _addresses(message.cc), _addresses(message.bcc)
    reply_to = _addresses(message.reply_to)
    attachments = list(_attachments(message))
    sender_name, sender_email = _split(sender)

    if provider == "resend":
        payload = {"from": sender, "to": to, "subject": message.subject}
        if cc:
            payload["cc"] = cc
        if bcc:
            payload["bcc"] = bcc
        if reply_to:
            payload["reply_to"] = reply_to
        if text:
            payload["text"] = text
        if html:
            payload["html"] = html
        if attachments:
            payload["attachments"] = [{"filename": f, "content": c} for f, c, _ in attachments]
        return "https://api.resend.com/emails", {"Authorization": f"Bearer {api_key}"}, payload

    if provider == "postmark":
        payload = {"From": sender, "To": ", ".join(to), "Subject": message.subject, "MessageStream": "outbound"}
        if cc:
            payload["Cc"] = ", ".join(cc)
        if bcc:
            payload["Bcc"] = ", ".join(bcc)
        if reply_to:
            payload["ReplyTo"] = ", ".join(reply_to)
        if text:
            payload["TextBody"] = text
        if html:
            payload["HtmlBody"] = html
        if attachments:
            payload["Attachments"] = [{"Name": f, "Content": c, "ContentType": t} for f, c, t in attachments]
        return "https://api.postmarkapp.com/email", {"X-Postmark-Server-Token": api_key}, payload

    def people(values):
        result = []
        for name, email in getaddresses(values):
            if email:
                result.append({"email": email, "name": name} if name else {"email": email})
        return result

    if provider == "brevo":
        sender_obj = {"email": sender_email, "name": sender_name} if sender_name else {"email": sender_email}
        payload = {"sender": sender_obj, "to": people(message.to), "subject": message.subject}
        if cc:
            payload["cc"] = people(message.cc)
        if bcc:
            payload["bcc"] = people(message.bcc)
        if reply_to:
            payload["replyTo"] = people(message.reply_to)[0]
        if text:
            payload["textContent"] = text
        if html:
            payload["htmlContent"] = html
        if attachments:
            payload["attachment"] = [{"name": f, "content": c} for f, c, _ in attachments]
        return "https://api.brevo.com/v3/smtp/email", {"api-key": api_key}, payload

    if provider == "sendgrid":
        personalization = {"to": people(message.to)}
        if cc:
            personalization["cc"] = people(message.cc)
        if bcc:
            personalization["bcc"] = people(message.bcc)
        from_obj = {"email": sender_email, "name": sender_name} if sender_name else {"email": sender_email}
        content = []
        if text:
            content.append({"type": "text/plain", "value": text})
        if html:
            content.append({"type": "text/html", "value": html})
        payload = {
            "personalizations": [personalization],
            "from": from_obj,
            "subject": message.subject,
            "content": content or [{"type": "text/plain", "value": " "}],
        }
        if reply_to:
            payload["reply_to"] = people(message.reply_to)[0]
        if attachments:
            payload["attachments"] = [{"filename": f, "content": c, "type": t} for f, c, t in attachments]
        return "https://api.sendgrid.com/v3/mail/send", {"Authorization": f"Bearer {api_key}"}, payload

    raise EmailApiError(f"unknown provider '{provider}'")


def post_json(url, headers, payload, timeout=20):
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json")
    request.add_header("User-Agent", "plane-railway")
    for name, value in headers.items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        detail = error.read(2000).decode("utf-8", "replace")
        raise EmailApiError(f"{url} answered {error.code}: {detail}") from None
    except urllib.error.URLError as error:
        raise EmailApiError(f"could not reach {url}: {error.reason}") from None


class EmailBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, **kwargs):
        # host, port, username, password, use_tls, use_ssl... are SMTP settings
        # that Plane passes in; they don't apply to an HTTPS API.
        super().__init__(fail_silently=fail_silently)
        self.api_key = os.environ.get("MAIL_API_KEY", "").strip()
        self.sender_override = os.environ.get("MAIL_FROM", "").strip()
        self.provider_setting = os.environ.get("MAIL_PROVIDER", "")

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        try:
            provider = detect_provider(self.api_key, self.provider_setting)
        except EmailApiError as error:
            logger.error("plane-railway mail: %s", error)
            if not self.fail_silently:
                raise
            return 0

        sent = 0
        for message in email_messages:
            if not message.recipients():
                continue
            sender = self.sender_override or message.from_email
            try:
                url, headers, payload = build_request(provider, self.api_key, message, sender)
                post_json(url, headers, payload)
                sent += 1
                logger.info("plane-railway mail: sent '%s' through %s", message.subject, provider)
            except EmailApiError as error:
                logger.error("plane-railway mail: %s", error)
                if not self.fail_silently:
                    raise
        return sent
