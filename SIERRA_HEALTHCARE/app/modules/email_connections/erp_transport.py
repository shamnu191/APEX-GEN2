"""Server-only service identity transports. No delegated OAuth/personal fallback.

Pure validation and transport code is independently testable without Flask or a
DB. A provider acceptance is SUBMITTED, not proof of inbox delivery. Ambiguous
network outcomes are quarantined instead of automatically sending duplicates.
"""
from __future__ import annotations
import base64
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.errors import HeaderParseError
from email.utils import formataddr
import json
import re
import smtplib
import socket
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, HTTPRedirectHandler, build_opener

class _NoCredentialRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "ERP mail redirects are not allowed", headers, fp)

# Never forward application secrets/Bearer headers to a redirect destination.
urlopen = build_opener(_NoCredentialRedirect()).open

MAX_RECIPIENTS = 100
MAX_ATTACHMENTS = 20
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024

@dataclass(frozen=True)
class SubmissionResult:
    success: bool
    error: str | None = None
    ambiguous: bool = False


def normalize_address(value):
    address = str(value or '').strip()
    if not address or len(address) > 320 or any(c in address for c in '\r\n\x00<>,;'):
        raise ValueError('Enter a valid email address without display-name or header text.')
    try:
        parsed = Address(addr_spec=address)
        if not parsed.username or not parsed.domain or '.' not in parsed.domain or parsed.domain.startswith('.') or parsed.domain.endswith('.'):
            raise ValueError()
        if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+',parsed.domain):
            raise ValueError()
        if not address.isascii() or len(parsed.username) > 64 or re.search(r'\s', address):
            raise ValueError()
    except (ValueError, IndexError, TypeError, HeaderParseError):
        raise ValueError('Enter a valid email address, such as name@company.example.') from None
    return address.lower()


def normalize_recipients(to, cc=None):
    def split(values):
        if values is None or values == '': return []
        if isinstance(values, str):
            if any(c in values for c in '\r\n\x00'): raise ValueError('Email addresses cannot contain newlines.')
            return [v.strip() for v in re.split('[,;]', values) if v.strip()]
        if isinstance(values, (list, tuple)) and all(isinstance(v, str) for v in values): return values
        raise ValueError('Recipients must be email addresses separated by commas or semicolons.')
    seen, primary, copies = set(), [], []
    for values, target in ((to, primary), (cc, copies)):
        for raw in split(values):
            email = normalize_address(raw)
            if email not in seen:
                seen.add(email); target.append(email)
    if not primary: raise ValueError('At least one To recipient is required.')
    if len(seen) > MAX_RECIPIENTS: raise ValueError('A message supports up to 100 distinct recipients.')
    return primary, copies


def validate_content(subject, text_body, html_body, attachments):
    subject = str(subject or '').strip()
    if not subject or len(subject) > 255 or any(c in subject for c in '\r\n\x00'):
        raise ValueError('Subject is required, must be at most 255 characters, and cannot contain newlines.')
    if not str(text_body or '').strip(): raise ValueError('Message is required.')
    if len(str(text_body)) > 1000000 or len(str(html_body or '')) > 2000000:
        raise ValueError('Message is too large.')
    if len(attachments or ()) > MAX_ATTACHMENTS: raise ValueError('Too many email attachments.')
    total = 0
    for file in attachments or ():
        name = str(file.filename)
        if not name or len(name) > 255 or any(c in name for c in '\r\n\x00/\\'):
            raise ValueError('Attachment filename is invalid.')
        size = len(file.content)
        if not 0 < size <= MAX_ATTACHMENT_BYTES: raise ValueError('An attachment is empty or too large.')
        total += size
        if not re.fullmatch(r'[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+', file.mimetype or ''):
            raise ValueError('Attachment content type is invalid.')
    if total > MAX_ATTACHMENT_BYTES: raise ValueError('Combined email attachments exceed 10 MB.')
    return subject


def configuration_error(sender, settings):
    if sender is None or not sender.enabled:
        return 'Central ERP email is not configured/enabled. Ask an Admin to configure the ERP Sender in Email Delivery. No personal mailbox was used.'
    try:
        normalize_address(sender.sender_email)
        if any(c in (sender.display_name or '') for c in '\r\n\x00'):
            return 'ERP sender display name is invalid.'
    except ValueError:
        return 'The configured ERP sender address is invalid.'
    if sender.provider == 'MICROSOFT_APP':
        if not all(settings.get(key) for key in ('ERP_EMAIL_TENANT_ID','ERP_EMAIL_CLIENT_ID','ERP_EMAIL_CLIENT_SECRET')):
            return 'Microsoft application email needs ERP_EMAIL_TENANT_ID, ERP_EMAIL_CLIENT_ID and ERP_EMAIL_CLIENT_SECRET in server secrets.'
        tenant = str(settings['ERP_EMAIL_TENANT_ID'])
        if not re.fullmatch(r'[A-Za-z0-9.-]+', tenant) or tenant.lower() in {'common','organizations','consumers'}:
            return 'Set a specific Microsoft tenant ID/domain for application-only ERP email.'
    elif sender.provider == 'SMTP':
        if not settings.get('MAIL_SERVER') or not settings.get('MAIL_USERNAME') or not settings.get('MAIL_PASSWORD'):
            return 'Configure the authorized ERP SMTP account using MAIL_SERVER, MAIL_USERNAME and MAIL_PASSWORD in server secrets.'
        if not settings.get('MAIL_USE_TLS', True) and not settings.get('ERP_MAIL_USE_SSL', False):
            return 'ERP SMTP requires STARTTLS or implicit TLS. Insecure plaintext sending is disabled.'
    else:
        return 'Choose Microsoft application or authorized SMTP for the ERP sender.'
    return None


def graph_token(settings):
    """Acquire an app token only. Never read UserEmailConnection/refresh tokens."""
    tenant = quote(str(settings['ERP_EMAIL_TENANT_ID']), safe='')
    request = Request(f'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token',
        data=urlencode({'client_id':settings['ERP_EMAIL_CLIENT_ID'], 'client_secret':settings['ERP_EMAIL_CLIENT_SECRET'],
                       'scope':'https://graph.microsoft.com/.default', 'grant_type':'client_credentials'}).encode(),
        headers={'Content-Type':'application/x-www-form-urlencoded'}, method='POST')
    try:
        with urlopen(request, timeout=20) as response:
            value = json.loads(response.read(1024*1024))
        token = value.get('access_token')
        if not isinstance(token, str) or not token: raise ValueError()
        return token
    except Exception:
        # Provider bodies may contain credentials, tokens or sensitive tenant data.
        raise ValueError('Microsoft application authentication failed. Check the tenant, app credential, admin consent and Mail.Send application authorization.') from None


def graph_payload(sender, to, cc, subject, text_body, html_body, attachments, message_id):
    message = {'subject':subject, 'body':{'contentType':'HTML' if html_body else 'Text','content':html_body or text_body},
        'toRecipients':[{'emailAddress':{'address':email}} for email in to],
        'ccRecipients':[{'emailAddress':{'address':email}} for email in cc],
        'from':{'emailAddress':{'address':sender.sender_email,'name':sender.display_name}},
        'internetMessageHeaders':[{'name':'X-APEX-Message-ID','value':str(message_id)}]}
    if attachments:
        message['attachments'] = [{'@odata.type':'#microsoft.graph.fileAttachment','name':file.filename,
            'contentType':file.mimetype,'contentBytes':base64.b64encode(file.content).decode('ascii')} for file in attachments]
    payload = json.dumps({'message':message,'saveToSentItems':True}, ensure_ascii=True).encode()
    if len(payload) > 3800000:
        raise ValueError('Microsoft inline message limit exceeded. Reduce the supporting attachments and retry; no mail was submitted.')
    return payload


def _smtp_connection(settings):
    host = str(settings['MAIL_SERVER'])
    port = int(settings.get('MAIL_PORT') or 587)
    timeout = min(max(int(settings.get('MAIL_TIMEOUT') or 20), 5), 60)
    if settings.get('ERP_MAIL_USE_SSL', False):
        smtp = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context())
    else:
        smtp = smtplib.SMTP(host, port, timeout=timeout)
        try:
            smtp.ehlo(); smtp.starttls(context=ssl.create_default_context()); smtp.ehlo()
        except Exception:
            smtp.close(); raise
    try:
        smtp.login(settings['MAIL_USERNAME'], settings['MAIL_PASSWORD'])
    except Exception:
        smtp.close(); raise
    return smtp


def verify_connection(sender, settings):
    error = configuration_error(sender, settings)
    if error: return SubmissionResult(False, error)
    try:
        if sender.provider == 'MICROSOFT_APP':
            graph_token(settings)
            return SubmissionResult(True, 'Application authentication succeeded. Mailbox authorization and delivery are confirmed only by an actual message submission.')
        smtp = _smtp_connection(settings)
        try: smtp.noop()
        finally: smtp.close()
        return SubmissionResult(True, 'SMTP TLS/authentication succeeded. This check did not send a message or verify recipient delivery.')
    except Exception:
        return SubmissionResult(False, 'Connection verification failed. Check authorized server credentials and provider permissions. No test message was sent.')


def submit_message(*, sender, settings, to, cc, subject, text_body, html_body=None, attachments=(), message_id):
    error = configuration_error(sender, settings)
    if error: return SubmissionResult(False, error)
    try:
        to, cc = normalize_recipients(to, cc)
        subject = validate_content(subject, text_body, html_body, attachments)
    except ValueError as exc:
        return SubmissionResult(False, str(exc))
    if sender.provider == 'MICROSOFT_APP':
        try:
            payload = graph_payload(sender,to,cc,subject,text_body,html_body,attachments,message_id)
            token = graph_token(settings)
        except ValueError as exc:
            return SubmissionResult(False,str(exc))
        url = f'https://graph.microsoft.com/v1.0/users/{quote(sender.sender_email,safe="")}/sendMail'
        request = Request(url, data=payload, headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
        try:
            with urlopen(request, timeout=30) as response:
                if response.status == 202: return SubmissionResult(True)
                return SubmissionResult(False, 'Provider returned an unexpected submission status; reconcile the ERP mailbox before retrying.', True)
        except HTTPError as exc:
            code = int(exc.code)
            if code >= 500 or code in {408, 504}:
                return SubmissionResult(False, f'Microsoft returned HTTP {code}; submission outcome is uncertain. Check the ERP mailbox before any resend.', True)
            return SubmissionResult(False, f'Microsoft rejected submission (HTTP {code}). Check Mail.Send application permission, mailbox scope and configured sender; no personal fallback was used.')
        except Exception:
            return SubmissionResult(False, 'Microsoft submission outcome is unknown after a network failure. Check the ERP mailbox before any resend.', True)
    smtp, submitted = None, False
    try:
        message = EmailMessage()
        message['From'] = formataddr((sender.display_name,sender.sender_email))
        message['To'] = ', '.join(to)
        if cc: message['Cc'] = ', '.join(cc)
        message['Subject'] = subject
        message['Message-ID'] = f'<apex-{message_id}@{sender.sender_email.rsplit("@",1)[1]}>'
        message['X-APEX-Message-ID'] = str(message_id)
        message.set_content(text_body)
        if html_body: message.add_alternative(html_body,subtype='html')
        for file in attachments:
            main, sub = file.mimetype.split('/',1)
            message.add_attachment(file.content,maintype=main,subtype=sub,filename=file.filename)
        smtp = _smtp_connection(settings)
        submitted = True
        refused = smtp.send_message(message,from_addr=sender.sender_email,to_addrs=to+cc)
        if refused:
            return SubmissionResult(False,'SMTP accepted some recipients and rejected others. Reconcile delivery before resending to avoid duplicates.',True)
        return SubmissionResult(True)
    except (smtplib.SMTPRecipientsRefused,smtplib.SMTPSenderRefused,smtplib.SMTPDataError):
        return SubmissionResult(False,'SMTP rejected the sender, recipient(s) or message. Check the authorized ERP SMTP account and address configuration.')
    except Exception:
        return SubmissionResult(False, 'SMTP submission outcome is unknown; reconcile the ERP mailbox before resending.' if submitted else 'SMTP TLS/authentication connection failed. Check the configured ERP transport.', submitted)
    finally:
        if smtp is not None:
            try: smtp.close()
            except Exception: pass
