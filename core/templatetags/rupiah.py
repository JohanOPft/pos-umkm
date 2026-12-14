from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django import template


register = template.Library()


def format_rupiah(value):
    """Format a stored amount for display as whole rupiah, without changing it."""
    try:
        amount = Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return ""
    formatted = f"{abs(int(amount)):,}".replace(",", ".")
    return f"-{formatted}" if amount < 0 else formatted


def format_rupiah_decimal(value):
    """Format a Decimal with two visible decimal places (used for HPP)."""
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return ""
    whole, fraction = f"{abs(amount):,.2f}".split(".")
    formatted = f"{whole.replace(',', '.')},{fraction}"
    return f"-{formatted}" if amount < 0 else formatted


def format_rupiah_input(value):
    """Format a payment input with Indonesian separators and no redundant ,00."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return ""
    if amount == amount.to_integral_value():
        return str(int(amount))
    return format_rupiah_decimal(amount)


register.filter("rupiah", format_rupiah)
register.filter("rupiah_decimal", format_rupiah_decimal)
