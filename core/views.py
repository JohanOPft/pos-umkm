from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import get_object_or_404, redirect, render
from django import forms
from django.db import IntegrityError, transaction

from core.audit import log_activity
from core.models import ActivityLog, Category
from core.permissions import owner_required


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name",)
        widgets = {"name": forms.TextInput(attrs={"class": "form-control", "maxlength": 100})}

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        matches = Category.objects.filter(name_key=name.casefold())
        if self.instance.pk:
            matches = matches.exclude(pk=self.instance.pk)
        if matches.exists():
            raise forms.ValidationError("Nama kategori sudah digunakan.")
        return name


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


@owner_required
def category_list(request):
    return render(request, "core/categories.html", {"categories": Category.objects.all()})


@owner_required
def category_create(request):
    form = CategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                category = form.save()
        except IntegrityError:
            form.add_error("name", "Nama kategori sudah digunakan.")
        else:
            log_activity(user=request.user, activity="kategori.ditambahkan", object_type="kategori",
                         object_id=category.pk, changes={"nama": {"baru": category.name}})
            return redirect("category_list")
    return render(request, "core/category_form.html", {"form": form, "heading": "Tambah kategori"})


@owner_required
def category_edit(request, pk):
    category = get_object_or_404(Category, pk=pk)
    form = CategoryForm(request.POST or None, instance=category)
    if request.method == "POST" and form.is_valid():
        old_name = category.name
        try:
            with transaction.atomic():
                category = form.save()
        except IntegrityError:
            form.add_error("name", "Nama kategori sudah digunakan.")
        else:
            log_activity(user=request.user, activity="kategori.diubah", object_type="kategori",
                         object_id=category.pk,
                         changes={"nama": {"lama": old_name, "baru": category.name}})
            return redirect("category_list")
    return render(request, "core/category_form.html", {"form": form, "heading": "Ubah kategori", "category": category})


@owner_required
def category_archive(request, pk):
    category = get_object_or_404(Category, pk=pk)
    if request.method == "POST" and not category.is_archived:
        category.is_archived = True
        category.save(update_fields=("is_archived",))
        log_activity(user=request.user, activity="kategori.diarsipkan", object_type="kategori",
                     object_id=category.pk, changes={"nama": category.name, "status": "diarsipkan"})
    return redirect("category_list")
