"""Development outbox, and the SMSAPI delivery report callback."""

import hmac
import logging
from datetime import UTC, datetime

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import SmsMessage

logger = logging.getLogger(__name__)

# SMSAPI delivery status codes (https://www.smsapi.pl/docs, "Lista statusów doręczenia").
DELIVERED = {404}
NOT_DELIVERED = {401, 402, 405, 406, 407, 412}
FINAL = {SmsMessage.Status.DELIVERED, SmsMessage.Status.UNDELIVERED}
MAX_REPORTS = 5  # SMSAPI batches up to 5 reports per request


@never_cache
@staff_member_required
def outbox_view(request):
    if settings.SMS_BACKEND != "outbox":
        raise Http404
    messages = SmsMessage.objects.select_related("booking")[:100]
    return render(request, "dev/outbox.html", {"sms_messages": messages})


def _done_at(value: str) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


@never_cache
@require_GET
def delivery_report(request, token):
    """SMSAPI calls this (GET) with comma-separated ``MsgId`` and ``status`` values.

    The secret ``SMSAPI_CALLBACK_TOKEN`` in the path authenticates the call (SMSAPI signs
    nothing). The reply must be the text ``OK``, otherwise SMSAPI retries.
    """
    expected = settings.SMSAPI_CALLBACK_TOKEN
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        raise Http404
    ids = request.GET.get("MsgId", "").split(",")[:MAX_REPORTS]
    statuses = request.GET.get("status", "").split(",")
    done = request.GET.get("donedate", "").split(",")
    for i, msg_id in enumerate(ids):
        msg_id = msg_id.strip()
        try:
            code = int(statuses[i])
        except (IndexError, ValueError):
            continue
        if not msg_id or not 100 <= code <= 999:
            continue
        message = SmsMessage.objects.filter(provider_id=msg_id[:64]).first()
        if message is None:
            continue  # unknown, or already deleted by retention
        if message.status in FINAL:
            continue  # a late interim report must not undo a final one
        message.delivery_code = code
        message.delivery_at = _done_at(done[i] if i < len(done) else "")
        if code in DELIVERED:
            message.status = SmsMessage.Status.DELIVERED
        elif code in NOT_DELIVERED:
            message.status = SmsMessage.Status.UNDELIVERED
            logger.warning("SMS %s not delivered (status %s)", message.pk, code)
        message.save(update_fields=["delivery_code", "delivery_at", "status"])
    return HttpResponse("OK", content_type="text/plain")
