from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from core.models import User


def role_required(*allowed_roles):
    """Require authentication and one of the listed roles at the view layer."""
    if not allowed_roles:
        raise ValueError("Setidaknya satu role harus diizinkan.")

    allowed_roles = frozenset(allowed_roles)

    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def wrapped(request, *args, **kwargs):
            if request.user.role not in allowed_roles:
                raise PermissionDenied("Anda tidak memiliki izin untuk membuka halaman ini.")
            return view_func(request, *args, **kwargs)

        wrapped._pos_access_policy = allowed_roles

        return wrapped

    return decorator


owner_required = role_required(User.Role.OWNER)
owner_or_cashier_required = role_required(User.Role.OWNER, User.Role.CASHIER)


def stock_in_required(view_func):
    """Allow Pemilik and only Kasir accounts explicitly granted stock-in access."""
    @wraps(view_func)
    @login_required
    def wrapped(request, *args, **kwargs):
        if not request.user.can_stock_in:
            raise PermissionDenied("Akun ini tidak diizinkan melakukan stok masuk.")
        return view_func(request, *args, **kwargs)

    wrapped._pos_access_policy = "stock_in"

    return wrapped
