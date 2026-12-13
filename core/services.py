"""Business services for inventory changes."""

from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.models import Product, StockMovement


class StockMovementError(Exception):
    """Base error for rejected stock movements."""


class InsufficientStockError(StockMovementError):
    """Raised when a movement would make stock negative."""


@transaction.atomic
def apply_stock_movement(
    *, product_id, movement_type, quantity, reason, user, reference="",
    movement_date=None, idempotency_key=None,
):
    """Apply a signed integer stock delta and append its immutable movement record.

    Positive deltas increase stock; negative deltas decrease it. ``adjustment``
    may move stock in either direction. All inventory changes must use this
    service so the product balance and movement record stay in sync.
    """
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity == 0:
        raise ValidationError({"quantity": "Perubahan stok harus berupa bilangan bulat bukan nol."})

    valid_types = {choice for choice, _label in StockMovement.MovementType.choices}
    if movement_type not in valid_types:
        raise ValidationError({"movement_type": "Jenis pergerakan stok tidak dikenal."})

    positive_types = {
        StockMovement.MovementType.OPENING,
        StockMovement.MovementType.INBOUND,
        StockMovement.MovementType.VOID,
    }
    negative_types = {
        StockMovement.MovementType.OUTBOUND,
        StockMovement.MovementType.SALE,
    }
    if movement_type in positive_types and quantity < 0:
        raise ValidationError({"quantity": "Jenis pergerakan ini harus menambah stok."})
    if movement_type in negative_types and quantity > 0:
        raise ValidationError({"quantity": "Jenis pergerakan ini harus mengurangi stok."})

    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError({"reason": "Alasan pergerakan stok wajib diisi."})
    reason = reason.strip()
    if len(reason) > 255:
        raise ValidationError({"reason": "Alasan maksimal 255 karakter."})
    reference = "" if reference is None else str(reference).strip()
    if len(reference) > 100:
        raise ValidationError({"reference": "Referensi maksimal 100 karakter."})
    movement_date = movement_date or timezone.localdate()
    if isinstance(movement_date, datetime):
        movement_date = movement_date.date()
    if not isinstance(movement_date, date):
        raise ValidationError({"movement_date": "Tanggal pergerakan tidak valid."})
    if not getattr(user, "is_authenticated", False) or user.pk is None:
        raise ValidationError({"user": "Pengguna yang masuk wajib dicatat."})

    product = Product.objects.select_for_update().get(pk=product_id)
    stock_before = product.stock
    stock_after = stock_before + quantity
    if stock_after < 0:
        raise InsufficientStockError(
            f"Stok tidak mencukupi: stok {stock_before}, perubahan {quantity}."
        )

    product.stock = stock_after
    product.save(update_fields=("stock",), _stock_service=True)
    return StockMovement.objects.create(
        product=product,
        movement_date=movement_date,
        movement_type=movement_type,
        quantity=quantity,
        stock_before=stock_before,
        stock_after=stock_after,
        reason=reason,
        reference=reference,
        user=user,
        actor_username=user.get_username(),
        idempotency_key=idempotency_key,
    )
