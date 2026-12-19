"""Development outbox: the SMS the site would have sent, codes included.

Available only to staff and only while ``SMS_BACKEND`` is ``outbox``.
"""

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache

from .models import SmsMessage


@never_cache
@staff_member_required
def outbox_view(request):
    if settings.SMS_BACKEND != "outbox":
        raise Http404
    messages = SmsMessage.objects.select_related("booking")[:100]
    return render(request, "dev/outbox.html", {"sms_messages": messages})
