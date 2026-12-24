"""R21: QR bank payment (SPD, "QR platba") to the salon's own IBAN.

The guest's bank app reads the account, the amount and the visit number (variable symbol) from the code.
No provider and no check that the money came: the salon sees it on its own account.
W44: a euro account outside CZ gets the EPC code (GiroCode) instead - German and other SEPA banks don't read SPD.
"""
import base64
import re
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional


# Czech banks read SPD in crowns; euro is part of the format and taken by some of them
CURRENCIES = ("CZK", "EUR")
# a deposit still on its way or being looked into: no second way to pay
_IN_FLIGHT = ("pending", "reconcile")
_PAID = ("paid", "partially_refunded")


def clean_iban(value: Optional[str]) -> Optional[str]:
    """The IBAN without spaces in capitals, or None when the check digits don't add up."""
    iban = re.sub(r"\s+", "", value or "").upper()
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", iban):
        return None
    digits = "".join(str(int(char, 36)) for char in iban[4:] + iban[:4])
    return iban if int(digits) % 97 == 1 else None


def _spd_value(text: str, limit: int) -> str:
    # "*" splits the fields; banks want plain capitals in the name
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", plain.replace("*", " ")).strip().upper()[:limit]


def spd_text(iban: str, amount: Decimal, currency: str, variable_symbol: int, recipient: str) -> str:
    fields = [
        "SPD", "1.0", f"ACC:{iban}", f"AM:{amount.quantize(Decimal('0.01'), ROUND_HALF_UP)}",
        f"CC:{currency}", f"X-VS:{variable_symbol}",
    ]
    name = _spd_value(recipient, 35)
    if name:
        fields.append(f"RN:{name}")
    return "*".join(fields)


# W44: Czech banks read SPD in both currencies; other euro accounts get EPC
SPD_COUNTRIES = ("CZ",)


def epc_text(iban: str, amount: Decimal, variable_symbol: int, recipient: str) -> str:
    """EPC QR 002: UTF-8, SEPA credit transfer, no BIC (allowed inside the EEA), the visit number as the text."""
    name = re.sub(r"\s+", " ", recipient or "").strip()[:70]
    return "\n".join(["BCD", "002", "1", "SCT", "", name, iban,
                      f"EUR{amount.quantize(Decimal('0.01'), ROUND_HALF_UP)}", "", "", str(variable_symbol)])


def amount_due(price, attempt) -> Optional[Decimal]:
    """What is left to pay for the visit: the price, or what a paid deposit left; None = nothing to ask."""
    if price is None:
        return None
    due = Decimal(str(price))
    if attempt is not None:
        if attempt.status in _IN_FLIGHT:
            return None
        if attempt.status in _PAID:
            due = Decimal(str(attempt.remaining_amount))
    due = due.quantize(Decimal("0.01"), ROUND_HALF_UP)
    return due if due > 0 else None


@dataclass(frozen=True)
class BankPayment:
    iban: str
    amount: Decimal
    currency: str
    variable_symbol: str
    spd: str
    # W44: "spd" (Czech QR platba) or "epc" (GiroCode); `spd` holds whichever text the code carries
    qr_format: str = "spd"

    def qr_png(self) -> Optional[bytes]:
        from app.api.core.qr_code import generate_qr_code_image

        return generate_qr_code_image(self.spd)

    def qr_png_base64(self) -> Optional[str]:
        png = self.qr_png()
        return base64.b64encode(png).decode("ascii") if png else None


def for_visit(db, visit) -> Optional[BankPayment]:
    """The QR payment for a planned visit of a salon that gave its IBAN, in a currency the code takes."""
    from app.api.core.service_payment_service import latest_attempt

    business = visit.business
    iban = clean_iban(getattr(business, "payment_iban", None))
    currency = (visit.currency_snapshot or "").upper()
    if iban is None or currency not in CURRENCIES or (visit.status or "planned") != "planned":
        return None
    amount = amount_due(visit.price, latest_attempt(db, visit))
    if amount is None:
        return None
    if currency == "EUR" and iban[:2] not in SPD_COUNTRIES:
        return BankPayment(iban=iban, amount=amount, currency=currency, variable_symbol=str(visit.id),
                           spd=epc_text(iban, amount, visit.id, business.name or ""), qr_format="epc")
    return BankPayment(iban=iban, amount=amount, currency=currency, variable_symbol=str(visit.id),
                       spd=spd_text(iban, amount, currency, visit.id, business.name or ""))
