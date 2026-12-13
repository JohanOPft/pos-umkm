from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import render

from core.audit import log_activity
from core.models import ActivityLog
from core.permissions import owner_required


@login_required
def beranda(request):
    return render(request, "core/beranda.html")


class AuditLoginView(LoginView):
    template_name = "registration/login.html"

    def form_valid(self, form):
        response = super().form_valid(form)
        log_activity(user=form.get_user(), activity="login", object_type="sesi")
        return response


class AuditLogoutView(LogoutView):
    def post(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            log_activity(user=request.user, activity="logout", object_type="sesi")
        return super().post(request, *args, **kwargs)


@owner_required
def activity_log(request):
    entries = ActivityLog.objects.select_related("user").all()[:200]
    return render(request, "core/activity_log.html", {"activity_logs": entries})
