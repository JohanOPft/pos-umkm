"""Business services for inventory changes."""

from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
import uuid
import secrets

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from core.audit import log_activity
from core.models import CashSession, Discount, Payment, Product, Sale, SaleItem, StockMovement, Income, Expense


def calculate_discount_amount(base, kind, value):
    """Calculate and round one configured discount to whole rupiah, capped at its base."""
    base = max(Decimal("0"), Decimal(base))
    value = Decimal(value)
    if kind == Discount.Kind.PERCENT:
        amount = (base * value / Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    elif kind == Discount.Kind.AMOUNT:
        amount = value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    else:
        raise ValidationError("Jenis diskon tidak dikenal.")
    return min(max(amount, Decimal("0")), base)


def calculate_cart_discounts(cart_items, product_discounts, transaction_discount=None, special_amount=Decimal("0")):
    """Apply product, automatic transaction, then special discounts in that order."""
    subtotal = Decimal("0.00")
    product_discount_total = Decimal("0.00")
    line_results = []
    for item in cart_items:
        product = item["product"]
        quantity = item["quantity"]
        line_subtotal = product.selling_price * quantity
        rule = product_discounts.get(product.pk)
        per_unit_discount = calculate_discount_amount(
            product.selling_price, rule.kind, rule.value
        ) if rule else Decimal("0")
        line_discount = per_unit_discount * quantity
        subtotal += line_subtotal
        product_discount_total += line_discount
        line_results.append({
            **item,
            "line_subtotal": line_subtotal,
            "product_discount": line_discount,
            "line_total": max(line_subtotal - line_discount, Decimal("0")),
        })

    after_product_discounts = max(subtotal - product_discount_total, Decimal("0"))
    transaction_discount_amount = (
        calculate_discount_amount(after_product_discounts, transaction_discount.kind, transaction_discount.value)
        if transaction_discount else Decimal("0")
    )
    after_automatic_discounts = max(after_product_discounts - transaction_discount_amount, Decimal("0"))
    special_discount_amount = Decimal(special_amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    special_discount_amount = min(max(special_discount_amount, Decimal("0")), after_automatic_discounts)
    total = max(after_automatic_discounts - special_discount_amount, Decimal("0"))
    return {
        "lines": line_results,
        "subtotal": subtotal,
        "product_discount": product_discount_total,
        "transaction_discount": transaction_discount_amount,
        "special_discount": special_discount_amount,
        "total": total,
    }


def allocate_proportional_discount(amount, items, weights):
    """Allocate a stored discount to lines in cents using largest remainders.

    Ties are resolved by item primary key (then input order), ensuring that
    apportioned line totals add back to the original transaction discount.
    """
    amount = Decimal(amount).quantize(Decimal("0.01"))
    if amount < 0:
        raise ValidationError("Diskon yang dialokasikan tidak boleh negatif.")
    if len(items) != len(weights):
        raise ValueError("Jumlah item dan bobot alokasi harus sama.")
    if not items:
        if amount:
            raise ValidationError("Diskon tidak dapat dialokasikan tanpa item transaksi.")
        return []
    weights = [max(Decimal("0"), Decimal(weight)) for weight in weights]
    total_weight = sum(weights, Decimal("0"))
    if amount == 0:
        return [Decimal("0.00") for _ in items]
    if total_weight <= 0:
        raise ValidationError("Diskon tidak dapat dialokasikan karena nilai item nol.")

    shares = []
    fractions = []
    for weight in weights:
        exact_share = amount * weight / total_weight
        rounded_down = exact_share.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        shares.append(rounded_down)
        fractions.append(exact_share - rounded_down)
    cents_left = int(((amount - sum(shares, Decimal("0"))) * 100).to_integral_value())
    order = sorted(range(len(items)), key=lambda index: (
        -fractions[index], getattr(items[index], "pk", None) or index, index
    ))
    for index in order[:cents_left]:
        shares[index] += Decimal("0.01")
    return shares


@transaction.atomic
def verify_special_discount_pin(*, login_user_id, pin):
    """Check the owner's PIN and rate limit failures for the currently logged-in account."""
    User = get_user_model()
    login_user = User.objects.select_for_update().filter(pk=login_user_id).first()
    if login_user is None:
        return "invalid", None
    now = timezone.now()
    if login_user.discount_pin_locked_until and login_user.discount_pin_locked_until > now:
        return "locked", None

    if login_user.discount_pin_locked_until and login_user.discount_pin_locked_until <= now:
        login_user.discount_pin_failed_attempts = 0
        login_user.discount_pin_window_started_at = None
        login_user.discount_pin_locked_until = None

    owner = next((candidate for candidate in User.objects.filter(role=User.Role.OWNER).exclude(owner_pin_hash="")
                  if candidate.check_owner_pin(pin)), None)
    if owner:
        login_user.discount_pin_failed_attempts = 0
        login_user.discount_pin_window_started_at = None
        login_user.discount_pin_locked_until = None
        login_user.save(update_fields=("discount_pin_failed_attempts", "discount_pin_window_started_at", "discount_pin_locked_until"))
        return "ok", owner

    window_start = login_user.discount_pin_window_started_at
    if window_start is None or now - window_start >= timedelta(minutes=15):
        login_user.discount_pin_window_started_at = now
        login_user.discount_pin_failed_attempts = 0
    login_user.discount_pin_failed_attempts += 1
    fields = ["discount_pin_failed_attempts", "discount_pin_window_started_at"]
    status = "invalid"
    if login_user.discount_pin_failed_attempts >= 5:
        login_user.discount_pin_locked_until = now + timedelta(minutes=15)
        fields.append("discount_pin_locked_until")
        status = "locked"
    login_user.save(update_fields=fields)
    return status, None


def calculate_expected_cash(opening_balance, cash_sales_net=Decimal("0.00")):
    """Drawer balance: opening float plus cash tenders net of customer change.

    Callers must pass cash tender less change; QRIS amounts are excluded.
    This input is zero until the sales/payment workflow is implemented.
    """
    return Decimal(opening_balance) + Decimal(cash_sales_net)


def calculate_session_cash(session):
    """Return cash-lane totals and expected balance for one session."""
    sales_cash = Payment.objects.filter(sale__cash_session=session, method=Payment.Method.CASH).aggregate(
        total=Sum("amount"))["total"] or Decimal("0.00")
    change = Sale.objects.filter(cash_session=session).aggregate(total=Sum("change"))["total"] or Decimal("0.00")
    refunds = Sale.objects.filter(cash_session=session, status=Sale.Status.VOID,
        refund_method=Sale.RefundMethod.CASH).aggregate(total=Sum("total"))["total"] or Decimal("0.00")
    incomes = Income.objects.filter(cash_session=session, payment_method=Income.PaymentMethod.CASH).aggregate(
        total=Sum("amount"))["total"] or Decimal("0.00")
    expenses = Expense.objects.filter(cash_session=session, payment_method=Expense.PaymentMethod.CASH).aggregate(
        total=Sum("amount"))["total"] or Decimal("0.00")
    sales_net = sales_cash - change
    cash_in = sales_cash + incomes
    cash_out = change + refunds + expenses
    return {
        "sales_cash": sales_cash, "change": change, "sales_net": sales_net,
        "refunds": refunds, "incomes": incomes, "expenses": expenses,
        "cash_in": cash_in, "cash_out": cash_out,
        "net_flow": cash_in - cash_out,
        "expected_balance": Decimal(session.opening_balance) + sales_net - refunds + incomes - expenses,
    }


@transaction.atomic
def record_cash_entry(*, entry_type, entry_date, category, amount, description, payment_method, user):
    """Record owner-entered other income or expense; cash rows belong to an open drawer session."""
    User = get_user_model()
    if getattr(user, "role", None) != User.Role.OWNER:
        raise ValidationError("Hanya Pemilik yang dapat mencatat pemasukan atau pengeluaran.")
    model = {"income": Income, "expense": Expense}.get(entry_type)
    if model is None:
        raise ValidationError("Jenis catatan keuangan tidak valid.")
    try:
        amount = Decimal(amount)
    except Exception as error:
        raise ValidationError("Nominal tidak valid.") from error
    if amount <= 0:
        raise ValidationError("Nominal harus lebih besar dari nol.")
    category = str(category).strip()
    description = str(description).strip()
    if not category or len(category) > 100:
        raise ValidationError("Kategori wajib diisi dan maksimal 100 karakter.")
    if not description or len(description) > 255:
        raise ValidationError("Keterangan wajib diisi dan maksimal 255 karakter.")
    if payment_method not in model.PaymentMethod.values:
        raise ValidationError("Metode pembayaran tidak valid.")
    cash_session = None
    if payment_method == model.PaymentMethod.CASH:
        cash_session = CashSession.objects.select_for_update().filter(closed_at__isnull=True).first()
        if cash_session is None:
            raise ValidationError("Catatan tunai hanya dapat dibuat saat ada sesi kasir terbuka.")
    entry = model.objects.create(date=entry_date, category=category, amount=amount,
        description=description, payment_method=payment_method, cash_session=cash_session,
        user=user, actor_username=user.get_username())
    label = "pemasukan" if entry_type == "income" else "pengeluaran"
    log_activity(user=user, activity=f"keuangan.{label}.dicatat", object_type=entry_type,
        object_id=entry.pk, changes={"tanggal": entry.date.isoformat(), "kategori": entry.category,
        "nominal": str(entry.amount), "metode": entry.get_payment_method_display(),
        "keterangan": entry.description})
    return entry


@transaction.atomic
def open_cash_session(*, opening_balance, user):
    amount = Decimal(opening_balance)
    if amount < 0:
        raise ValidationError({"opening_balance": "Modal awal tidak boleh negatif."})
    if not getattr(user, "is_authenticated", False) or user.pk is None:
        raise ValidationError({"user": "Pengguna yang masuk wajib dicatat."})
    if CashSession.objects.filter(closed_at__isnull=True).exists():
        raise ValidationError("Masih ada sesi kasir yang terbuka.")
    try:
        return CashSession.objects.create(opening_balance=amount, opened_by=user)
    except IntegrityError:
        raise ValidationError("Masih ada sesi kasir yang terbuka.")


@transaction.atomic
def close_cash_session(*, session_id, physical_cash, user, cash_sales_net=Decimal("0.00")):
    session = CashSession.objects.select_for_update().get(pk=session_id)
    if not session.is_open:
        raise ValidationError("Sesi kasir sudah ditutup.")
    physical = Decimal(physical_cash)
    if physical < 0:
        raise ValidationError({"physical_cash": "Uang fisik tidak boleh negatif."})
    expected = calculate_session_cash(session)["expected_balance"]
    session.expected_balance = expected
    session.physical_cash = physical
    session.difference = physical - expected
    session.closed_at = timezone.now()
    session.closed_by = user
    session.save(update_fields=("expected_balance", "physical_cash", "difference", "closed_at", "closed_by", "open_slot"))
    return session


class StockMovementError(Exception):
    """Base error for rejected stock movements."""


class InsufficientStockError(StockMovementError):
    """Raised when a movement would make stock negative."""


@transaction.atomic
def create_sale(*, cart, cash_session_id, cashier, cash_amount, qris_amount, idempotency_key,
                special_amount=Decimal("0"), qris_confirmed=False):
    """Persist a fully server-priced sale, tender and stock movements atomically."""
    existing = Sale.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        return existing, False
    session = CashSession.objects.select_for_update().filter(pk=cash_session_id, closed_at__isnull=True).first()
    if not session:
        raise ValidationError("Sesi kasir tidak terbuka.")
    existing = Sale.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        return existing, False
    if not cart:
        raise ValidationError("Keranjang masih kosong.")
    products = list(Product.objects.select_for_update().filter(pk__in=cart, is_archived=False).order_by("pk"))
    if len(products) != len(cart):
        raise ValidationError("Produk keranjang tidak tersedia.")
    items = []
    for product in products:
        quantity = cart.get(str(product.pk))
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValidationError("Jumlah produk tidak valid.")
        if quantity > product.stock:
            raise InsufficientStockError(f"Stok {product.name} tidak mencukupi.")
        items.append({"product": product, "quantity": quantity})
    discounts = list(Discount.objects.filter(is_active=True).select_related("product"))
    product_discounts = {d.product_id: d for d in discounts if d.scope == Discount.Scope.PRODUCT}
    transaction_discount = next((d for d in discounts if d.scope == Discount.Scope.TRANSACTION), None)
    totals = calculate_cart_discounts(items, product_discounts, transaction_discount, special_amount)
    cash, qris = Decimal(cash_amount), Decimal(qris_amount)
    if cash < 0 or qris < 0 or cash + qris < totals["total"]:
        raise ValidationError("Pembayaran kurang dari total transaksi.")
    if qris and qris > totals["total"]:
        raise ValidationError("Nominal QRIS tidak boleh melebihi total transaksi.")
    if qris and not qris_confirmed:
        raise ValidationError("Konfirmasi penerimaan QRIS terlebih dahulu.")
    sale = Sale.objects.create(
        number=f"TRX-{timezone.localtime():%Y%m%d%H%M%S}-{secrets.token_hex(3).upper()}",
        idempotency_key=idempotency_key, cash_session=session, cashier=cashier,
        subtotal=totals["subtotal"], product_discount=totals["product_discount"],
        transaction_discount=totals["transaction_discount"], special_discount=totals["special_discount"],
        total=totals["total"], change=max(cash + qris - totals["total"], Decimal("0")),
    )
    if cash:
        Payment.objects.create(sale=sale, method=Payment.Method.CASH, amount=cash)
    if qris:
        Payment.objects.create(sale=sale, method=Payment.Method.QRIS, amount=qris)
    line_data = {line["product"].pk: line for line in totals["lines"]}
    for item in items:
        product, quantity = item["product"], item["quantity"]
        line = line_data[product.pk]
        SaleItem.objects.create(sale=sale, product=product, product_name=product.name, quantity=quantity,
            selling_price_snapshot=product.selling_price, average_cost_snapshot=product.average_cost,
            product_discount=line["product_discount"], line_total=line["line_total"])
        apply_stock_movement(product_id=product.pk, movement_type=StockMovement.MovementType.SALE,
            quantity=-quantity, reason="Penjualan", reference=sale.number, user=cashier,
            idempotency_key=uuid.uuid5(idempotency_key, str(product.pk)))
    return sale, True


@transaction.atomic
def void_sale(*, sale_id, user, pin, reason, refund_method):
    """Void one completed sale and restore inventory and weighted cost atomically."""
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason:
        raise ValidationError({"reason": "Alasan pembatalan wajib diisi."})
    if len(reason) > 255:
        raise ValidationError({"reason": "Alasan maksimal 255 karakter."})
    if refund_method not in Sale.RefundMethod.values:
        raise ValidationError({"refund_method": "Metode pengembalian tidak valid."})
    if not getattr(user, "is_authenticated", False) or user.pk is None:
        raise ValidationError({"user": "Pengguna yang masuk wajib dicatat."})

    sale = Sale.objects.select_for_update().get(pk=sale_id)
    if sale.status == Sale.Status.VOID:
        raise ValidationError("Transaksi sudah dibatalkan.")
    session = CashSession.objects.select_for_update().get(pk=sale.cash_session_id)
    if not session.is_open:
        raise ValidationError("Transaksi hanya dapat dibatalkan selama sesi kasirnya masih terbuka.")

    pin_status, approving_owner = verify_special_discount_pin(login_user_id=user.pk, pin=pin)
    if pin_status != "ok":
        return pin_status, None

    items = list(sale.items.select_related("product").order_by("product_id", "pk"))
    for item in items:
        product = Product.objects.select_for_update().get(pk=item.product_id)
        previous_stock = product.stock
        previous_average_cost = product.average_cost
        movement = apply_stock_movement(
            product_id=product.pk,
            movement_type=StockMovement.MovementType.VOID,
            quantity=item.quantity,
            reason=reason,
            reference=f"void:{sale.number}",
            user=user,
            idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL, f"pos-umkm:void:{sale.pk}:{item.pk}"),
        )
        weighted_value = Decimal(previous_stock) * previous_average_cost
        weighted_value += Decimal(item.quantity) * item.average_cost_snapshot
        new_average_cost = (weighted_value / Decimal(movement.stock_after)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        product.refresh_from_db()
        product.average_cost = new_average_cost
        product.save(update_fields=("average_cost",))

    sale.status = Sale.Status.VOID
    sale.void_reason = reason
    sale.voided_at = timezone.now()
    sale.voided_by = user
    sale.void_approved_by = approving_owner
    sale.refund_method = refund_method
    sale.save(update_fields=("status", "void_reason", "voided_at", "voided_by", "void_approved_by", "refund_method"))
    log_activity(user=user, activity="kasir.transaksi.void", object_type="transaksi", object_id=sale.pk,
                 changes={"nomor": sale.number, "alasan": reason, "metode_pengembalian": sale.get_refund_method_display(),
                          "disetujui_oleh": approving_owner.username})
    return "ok", approving_owner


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
