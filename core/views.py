from django.shortcuts import render
from django.contrib.auth.decorators import login_required


@login_required
def beranda(request):
    return render(request, "core/beranda.html")
