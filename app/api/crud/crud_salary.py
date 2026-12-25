from typing import Optional, List, Tuple
from datetime import datetime
from sqlalchemy.orm import Session
from sqlalchemy import and_, case, func, or_, select
from app.api.core.pagination import PaginationParams
from app.db.models.salary_calculation import SalaryCalculation
from app.db.models.salary_adjustment import SalaryAdjustment
from app.db.models.salary_payment import SalaryPayment
from app.db.models.employee import Employee
from app.db.models.visit import Visit
from app.db.models.visit_item import VisitItem
from app.api.crud import crud_employee
from app.schemas.salary import (
    SalaryCalculationUpdate,
    SalaryAdjustmentCreate,
    SalaryPaymentCreate,
    SalaryPaymentUpdate
)
from app.api.core.clock import utcnow
from decimal import Decimal, ROUND_HALF_UP, localcontext, Inexact, Rounded
from functools import wraps
import logging

logger = logging.getLogger(__name__)
from app.api.core.payroll_money import PayrollError, amount, rate, currency as valid_currency
from app.db.models.salary_period import SalaryPeriod
from app.api.core.visit_settlement_projection import SettlementScope, read_settlement


def _exact_context(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        with localcontext() as ctx:
            ctx.prec = 80
            ctx.traps[Inexact] = False
            ctx.traps[Rounded] = False
            return fn(*args, **kwargs)
    return call


def _commission(revenue, percentage):
    revenue = amount(revenue)
    percentage = rate(percentage)
    with localcontext() as ctx:
        ctx.prec = max(80, len(revenue.as_tuple().digits) + len(percentage.as_tuple().digits) + 10)
        ctx.traps[Inexact] = False
        ctx.traps[Rounded] = False
        return (revenue * percentage / 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def _mirror(calc, name, value):
    value = amount(value, signed=name == 'adjustments_total')
    setattr(calc, name + '_exact', value)
    setattr(calc, name, float(value))


def _lock_employee(db, employee_id):
    employee = db.query(Employee).filter(Employee.id == employee_id).populate_existing().with_for_update().first()
    if not employee:
        raise PayrollError('payroll_employee_missing')
    return employee


@_exact_context
def _lock_calc(db, calc_id, known=True):
    # All writers take employee first, then calculation, then child rows.
    employee_id = db.query(SalaryCalculation.employee_id).filter(SalaryCalculation.id == calc_id).scalar()
    if employee_id is None:
        raise PayrollError('payroll_calculation_missing')
    _lock_employee(db, employee_id)
    calc = db.query(SalaryCalculation).filter(SalaryCalculation.id == calc_id).populate_existing().with_for_update().one()
    if known:
        if calc.currency is None or calc.salary_period_id is None:
            raise PayrollError('payroll_legacy_review')
        _validate_calc(db, calc)
    return calc


@_exact_context
def _validate_calc(db, calc):
    valid_currency(calc.currency)
    period = db.query(SalaryPeriod).filter(SalaryPeriod.id == calc.salary_period_id).populate_existing().first()
    if period is None or (period.employee_id, period.business_id, period.period_start, period.period_end) != (
            calc.employee_id, calc.business_id_snapshot, calc.period_start, calc.period_end):
        raise PayrollError('payroll_snapshot_review')
    base = amount(period.base_salary_exact)
    if period.base_salary_currency is not None or base:
        valid_currency(period.base_salary_currency)
    expected_base = base if calc.currency == period.base_salary_currency else Decimal(0)
    if period.rule_snapshot is not None:
        # a rule pays by service, category and fixed sums - no single rate to check against
        expected_commission = amount(calc.commission_amount_exact)
    else:
        expected_commission = _commission(calc.total_revenue_exact, period.commission_percentage)
    if amount(calc.base_salary_exact) != expected_base or amount(calc.commission_amount_exact) != expected_commission:
        raise PayrollError('payroll_snapshot_review')
    if amount(calc.total_salary_exact) != expected_base + expected_commission:
        raise PayrollError('payroll_snapshot_review')


def _completed(db, calc):
    return db.query(SalaryPayment).filter(SalaryPayment.salary_calculation_id == calc.id,
        SalaryPayment.status == 'completed').order_by(SalaryPayment.id).all()


@_exact_context
def _sync(db, calc):
    with db.no_autoflush:
        adjustments = db.query(SalaryAdjustment).filter(SalaryAdjustment.salary_calculation_id == calc.id).all()
        payments = _completed(db, calc)
    for child in [*adjustments, *payments]:
        if child.currency != calc.currency or child.amount_exact is None:
            raise PayrollError('payroll_legacy_review')
    total_adjustments = sum((amount(a.amount_exact, signed=True) for a in adjustments), Decimal(0))
    paid = sum((amount(p.amount_exact) for p in payments), Decimal(0))
    total = amount(calc.total_salary_exact) + total_adjustments
    if total < 0 or total < paid:
        raise PayrollError('payroll_total_below_paid')
    _mirror(calc, 'adjustments_total', total_adjustments)
    _mirror(calc, 'total_with_adjustments', total)
    _mirror(calc, 'paid_amount', paid)
    calc.payment_status = 'paid' if paid >= total else ('partial' if paid else 'unpaid')
    calc.is_paid = calc.payment_status == 'paid'
    calc.paid_at = (calc.paid_at or utcnow()) if calc.is_paid else None


PAYMENT_WARNINGS = ('payment_missing', 'payment_review', 'materials_currency', 'rule_currency', 'sales_currency')
# reasons that only say "a cash or card mark without an amount" - the amounts that are there still hold
_PAYROLL_SOFT_REASONS = {'manual_amount_unknown', 'mixed_settlement_history'}


def _paid_share(db, business_id, visit_id, visit, own, whole):
    """This master's part of what the visit was paid (Damir 06.12): the recorded payment, capped at the
    price after discounts; nothing recorded - the price after discounts and a warning. The master gets
    their services' part of it: own prices x paid / the visit's quoted price."""
    if not own:
        return Decimal(0), None
    try:
        facts = read_settlement(db, SettlementScope(visit_id, business_id, visit['client_id'], visit['specialist_id']))
    except ValueError:
        facts = None
    gross = amount(facts.gross_quote) if facts is not None and facts.gross_quote is not None else Decimal(0)
    if not gross:
        return own, 'payment_review'
    price_after = amount(facts.price_after_loyalty) if facts.price_after_loyalty is not None else gross
    price_after = min(price_after, gross)
    if any(reason not in _PAYROLL_SOFT_REASONS for reason in facts.reasons):
        paid, flag = price_after, 'payment_review'
    else:
        received = sum((amount(value, signed=True) for value in (
            facts.provider_net, facts.manual_received, facts.gift_money_coverage, facts.gift_package_coverage)
            if value is not None), Decimal(0))
        received -= amount(facts.manual_refunded) if facts.manual_refunded is not None else Decimal(0)
        if received > 0:
            paid, flag = min(received, price_after), None
        else:
            paid, flag = price_after, 'payment_missing'
    return (own * paid / gross).quantize(Decimal('.01'), rounding=ROUND_HALF_UP), flag


def _salon_materials_mode(db, business_id):
    from app.db.models.business import Business
    return db.query(Business.payroll_materials_mode).filter(Business.id == business_id).scalar() or 'none'


def _salon_tips_share(db, business_id):
    """The master's part of tips for a new period; None while the salon has tips off."""
    from app.db.models.business import Business
    row = db.query(Business.tips_enabled, Business.payroll_tips_share).filter(Business.id == business_id).first()
    return row.payroll_tips_share if row and row.tips_enabled else None


def _tips_line(db, calc, share, visits, created_by_id):
    """The master's part of the tips on these visits: each tip split by the master's share of the visit's
    services, times the period's tips part. One adjustment line of type "tips", replaced on every recount."""
    db.flush()
    removed = db.query(SalaryAdjustment).filter(SalaryAdjustment.salary_calculation_id == calc.id,
                                                SalaryAdjustment.type == 'tips').delete(synchronize_session=False)
    total = Decimal(0)
    if share is not None:
        for visit in visits:
            own, whole = visit['share']
            if visit['tip'] and whole:
                total += (amount(visit['tip']) * own / whole * rate(share) / 100).quantize(
                    Decimal('.01'), rounding=ROUND_HALF_UP)
    if total > 0:
        db.add(SalaryAdjustment(salary_calculation_id=calc.id, type='tips', amount=float(total), amount_exact=total,
                                currency=calc.currency, created_by_id=created_by_id or calc.calculated_by_id,
                                description='Tips on the visits'))
        db.flush()
    if removed or total > 0:
        _sync(db, calc)


def _salon_sales_share(db, business_id):
    """The master's part of product sales for a new period (R1); 0 - sales are not paid."""
    from app.db.models.business import Business
    return db.query(Business.payroll_sales_share).filter(Business.id == business_id).scalar() or Decimal(0)


def _sales(db, business_id, user_id, period_start, period_end):
    """The live product sales counted for this master in the period: {currency: [(sale_id, total)]}."""
    from app.db.models.stock import ProductSale
    rows = db.query(ProductSale.id, ProductSale.total, ProductSale.currency).filter(
        ProductSale.business_id == business_id, ProductSale.specialist_id == user_id,
        ProductSale.voided_at.is_(None), ProductSale.sold_at >= period_start, ProductSale.sold_at < period_end,
    ).order_by(ProductSale.id).all()
    found = {}
    for row in rows:
        found.setdefault(row.currency, []).append((row.id, amount(row.total)))
    return found


def _sales_line(db, calc, share, sales, created_by_id):
    """The master's part of their product sales in the calculation's currency: one adjustment line of type
    "product_sales", replaced on every recount. A period counted before R1 (share NULL) or at 0 % pays none."""
    db.flush()
    removed = db.query(SalaryAdjustment).filter(SalaryAdjustment.salary_calculation_id == calc.id,
                                                SalaryAdjustment.type == 'product_sales').delete(synchronize_session=False)
    total = Decimal(0)
    if share:
        sold = sum((value for _, value in sales.get(calc.currency, ())), Decimal(0))
        total = (sold * rate(share) / 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    if total > 0:
        db.add(SalaryAdjustment(salary_calculation_id=calc.id, type='product_sales', amount=float(total),
                                amount_exact=total, currency=calc.currency,
                                created_by_id=created_by_id or calc.calculated_by_id, description='Product sales'))
        db.flush()
    if removed or total > 0:
        _sync(db, calc)


def _materials_cost(db, business_id, currency, shares):
    """What the materials written off on these visits cost this master: each visit's cost in the visit's
    currency, split by the master's share of the services. Products priced in another currency can't be
    counted without FX - those visits are returned to be flagged."""
    from app.db.models.product import Product
    from app.db.models.product_usage import ProductUsage
    if not shares:
        return Decimal(0), []
    # XT-1200: at the purchase price, the sale price where none is set
    unit_cost = func.coalesce(Product.purchase_price, Product.price_per_unit).label('unit_cost')
    rows = db.query(ProductUsage.visit_id, ProductUsage.quantity, unit_cost, Product.currency).join(
        Product, Product.id == ProductUsage.product_id).filter(
        ProductUsage.business_id == business_id, ProductUsage.visit_id.in_(list(shares))).all()
    cost = {}; foreign = set()
    for row in rows:
        if row.unit_cost is None or not row.quantity:
            continue
        if row.currency != currency:
            foreign.add(row.visit_id)
            continue
        cost[row.visit_id] = cost.get(row.visit_id, Decimal(0)) + Decimal(str(row.quantity)) * Decimal(str(row.unit_cost))
    total = Decimal(0)
    for visit_id, value in cost.items():
        own, whole = shares[visit_id]
        if whole:
            total += (value * own / whole).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    return total, sorted(foreign)


def _materials_line(db, calc, mode, cost, commission_rate, created_by_id):
    """The materials deduction is one adjustment line of type "materials", replaced on every recount.
    It never takes the pay below zero."""
    db.flush()
    removed = db.query(SalaryAdjustment).filter(SalaryAdjustment.salary_calculation_id == calc.id,
                                                SalaryAdjustment.type == 'materials').delete(synchronize_session=False)
    cut = Decimal(0)
    if mode == 'full':
        cut = cost
    elif mode == 'commission':
        cut = (cost * rate(commission_rate) / 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    if cut > 0:
        others = db.query(SalaryAdjustment).filter(SalaryAdjustment.salary_calculation_id == calc.id).all()
        room = amount(calc.total_salary_exact) + sum((amount(a.amount_exact, signed=True) for a in others), Decimal(0))
        cut = min(cut, max(room, Decimal(0)))
    if cut > 0:
        value = -cut
        db.add(SalaryAdjustment(salary_calculation_id=calc.id, type='materials', amount=float(value),
                                amount_exact=value, currency=calc.currency, created_by_id=created_by_id or calc.calculated_by_id,
                                description='Materials written off on the visits'))
        db.flush()
    if removed or cut > 0:
        # only then: a fresh calculation keeps the status it was given above
        _sync(db, calc)


def _scheduled_time(db, business_id, user_id, period_start, period_end):
    """Scheduled hours and shifts (days with any scheduled time) of the employee in the period, by the weekly
    schedule in the salon's timezone; a day's exception wins (closed - nothing, else its hours)."""
    from datetime import timedelta
    from app.api.core.availability import _utc_window, _windows_for_day, salon_zone
    from app.db.models.business import Business
    from app.db.models.schedule_exception import ScheduleException
    from app.db.models.work_schedule import WorkSchedule
    from zoneinfo import ZoneInfo
    zone = salon_zone(db.query(Business.timezone).filter(Business.id == business_id).scalar() or 'UTC')
    schedules = {user_id: [(row.weekday, row.start_time, row.end_time) for row in
                           db.query(WorkSchedule).filter(WorkSchedule.specialist_id == user_id)]}
    utc = ZoneInfo('UTC')
    first = period_start.replace(tzinfo=utc).astimezone(zone).date()
    last = period_end.replace(tzinfo=utc).astimezone(zone).date()
    exceptions = {user_id: {row.exception_date: ((None, None) if row.is_closed else (row.start_time, row.end_time))
                            for row in db.query(ScheduleException).filter(
                                ScheduleException.specialist_id == user_id,
                                ScheduleException.exception_date >= first, ScheduleException.exception_date <= last)}}
    seconds = 0; shifts = 0; day = first
    while day <= last:
        worked = 0
        for start, end in _windows_for_day(user_id, day, schedules, exceptions):
            for left, right in _utc_window(day, start, end, zone):
                left, right = max(left, period_start), min(right, period_end)
                if left < right:
                    worked += (right - left).total_seconds()
        seconds += worked; shifts += worked > 0
        day += timedelta(days=1)
    return Decimal(str(seconds)) / 3600, shifts


def _auto_line(db, calc, kind, value, description, created_by_id):
    """One automatic adjustment line of this type, replaced on every recount; none when the value is zero."""
    db.flush()
    removed = db.query(SalaryAdjustment).filter(SalaryAdjustment.salary_calculation_id == calc.id,
                                                SalaryAdjustment.type == kind).delete(synchronize_session=False)
    value = value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    if value:
        db.add(SalaryAdjustment(salary_calculation_id=calc.id, type=kind, amount=float(value), amount_exact=value,
                                currency=calc.currency, created_by_id=created_by_id or calc.calculated_by_id,
                                description=description))
        db.flush()
    if removed or value:
        _sync(db, calc)
    return value


def _attendance_and_minimum(db, calc, snapshot, business_id, user_id, period_start, period_end, created_by_id):
    """F1.2c, from the scheme's default rule, in its currency: attendance pay by the schedule, then the top-up to
    the guaranteed minimum of base + services + attendance (tips and manual lines are not part of it)."""
    definition = (snapshot or {}).get('definition') or {}
    applies = snapshot is not None and snapshot.get('currency') == calc.currency
    attendance = Decimal(0)
    if applies and definition.get('attendance'):
        hours, shifts = _scheduled_time(db, business_id, user_id, period_start, period_end)
        pay = Decimal(str(definition['attendance']['value']))
        attendance = pay * (hours if definition['attendance']['kind'] == 'hour' else shifts)
    attendance = _auto_line(db, calc, 'attendance', attendance, 'Attendance by the work schedule', created_by_id)
    minimum = Decimal(str(definition.get('minimum') or 0)) if applies else Decimal(0)
    top_up = max(minimum - amount(calc.total_salary_exact) - attendance, Decimal(0))
    _auto_line(db, calc, 'minimum', top_up, 'Top-up to the guaranteed minimum', created_by_id)


def _scheme_snapshot(db, employee_id, period_start, period_end):
    """The scheme in effect at the period's start and a snapshot of its rule (F1.2a); (None, None) - none.
    A scheme starting inside the period would split it: refuse instead of guessing."""
    from app.db.models.payroll_rule import EmployeePayrollScheme, PayrollRule, PayrollScheme
    rows = db.query(EmployeePayrollScheme).filter(EmployeePayrollScheme.employee_id == employee_id,
                                                  EmployeePayrollScheme.valid_from < period_end).order_by(
        EmployeePayrollScheme.valid_from).all()
    if any(row.valid_from > period_start for row in rows):
        raise PayrollError('payroll_scheme_changed_in_period')
    if not rows:
        return None, None
    scheme = db.get(PayrollScheme, rows[-1].scheme_id)
    rule = db.get(PayrollRule, scheme.rule_id)
    snapshot = {'scheme_id': scheme.id, 'scheme_name': scheme.name, 'kind': scheme.kind, 'rule_id': rule.id,
                'rule_name': rule.name, 'currency': rule.currency, 'definition': rule.definition, 'steps': []}
    for step in scheme.steps or []:
        step_rule = db.get(PayrollRule, step['rule_id'])
        snapshot['steps'].append({'criterion': step['criterion'], 'rule_id': step_rule.id, 'rule_name': step_rule.name,
                                  'currency': step_rule.currency, 'definition': step_rule.definition})
    return scheme.id, snapshot


def _metric(db, business_id, criterion, period_start, period_end, gross, own_services):
    """A criterion's value over the period: the employee's base or number of own services, or the salon's
    quoted revenue after discounts / number of services on completed visits."""
    if criterion['scope'] == 'employee':
        if criterion['metric'] == 'revenue':
            return gross.get(criterion['currency'], Decimal(0))
        return Decimal(own_services)
    done = [Visit.business_id == business_id, Visit.deleted_at.is_(None), Visit.status == 'completed',
            Visit.date_start >= period_start, Visit.date_start < period_end]
    if criterion['metric'] == 'revenue':
        prices = db.query(Visit.price).filter(*done, Visit.currency_snapshot == criterion['currency']).all()
        return sum((amount(row.price) for row in prices if row.price is not None), Decimal(0))
    with_items = db.query(func.count(VisitItem.id)).join(Visit, Visit.id == VisitItem.visit_id).filter(*done).scalar()
    without = db.query(func.count(Visit.id)).filter(*done, ~Visit.items.any()).scalar()
    return Decimal(with_items + without)


def _choose_rule(db, business_id, snapshot, period_start, period_end, gross, own_services):
    """The planned scheme's first criterion met, else the default rule (F1.2b). Returns (rule, applied)."""
    for index, step in enumerate(snapshot.get('steps') or []):
        value = _metric(db, business_id, step['criterion'], period_start, period_end, gross, own_services)
        if value > Decimal(str(step['criterion']['above'])):
            return step, {'rule_id': step['rule_id'], 'rule_name': step['rule_name'], 'step': index, 'metric': str(value)}
    return snapshot, {'rule_id': snapshot['rule_id'], 'rule_name': snapshot['rule_name'], 'step': None, 'metric': None}


class _RulePay:
    """How a rule snapshot pays one service: its own value, else its category's, else the default."""

    def __init__(self, db, snapshot, service_ids):
        definition = snapshot['definition']
        self.currency = snapshot.get('currency')
        self.default = definition['services']
        self.by_service = {item['service_id']: item for item in definition.get('overrides', []) if item.get('service_id')}
        self.by_category = {item['category'].casefold(): item for item in definition.get('overrides', [])
                            if item.get('category')}
        self.categories = {}
        ids = [sid for sid in service_ids if sid is not None]
        if ids and self.by_category:
            from app.db.models.service import Service
            self.categories = {row.id: (row.category or '').casefold()
                               for row in db.query(Service.id, Service.category).filter(Service.id.in_(ids))}

    def pay(self, service_id):
        if service_id in self.by_service:
            return self.by_service[service_id]
        return self.by_category.get(self.categories.get(service_id), self.default)

    @staticmethod
    def default_rate(snapshot):
        services = snapshot['definition']['services']
        return rate(services['value']) if services['kind'] == 'percent' else Decimal(0)


def _rule_commission(rules, unit, items, ratio, flags, visit_id):
    """Pay for one visit's own services: percent of each service's part of the base, or the fixed sum."""
    total = Decimal(0)
    for price, service_id in items:
        pay = rules.pay(service_id)
        value = Decimal(str(pay['value']))
        if pay['kind'] == 'percent':
            total += amount(price) * ratio * rate(value) / 100
        elif rules.currency == unit:
            total += value
        else:
            flags.setdefault(unit, {}).setdefault('rule_currency', []).append(visit_id)
    return total


def _write_lines(db, calc, counted, rules, commission_rate, found):
    """F2: one line per own service of each counted visit, written again on every recount. The commission stays
    counted on the sum (rounded once), so the lines' amounts may differ from it by rounding cents."""
    from app.db.models.salary_calculation_line import SalaryCalculationLine
    from app.db.models.service import Service
    db.flush()
    db.query(SalaryCalculationLine).filter(SalaryCalculationLine.salary_calculation_id == calc.id).delete(
        synchronize_session=False)
    marks = {}
    for kind in ('payment_missing', 'payment_review', 'rule_currency'):
        for visit_id in found.get(kind, []):
            marks.setdefault(visit_id, []).append(kind)
    ids = {sid for visit in counted.values() for _, sid in visit['items'] if sid is not None}
    names = {row.id: row.name for row in db.query(Service.id, Service.name).filter(Service.id.in_(ids))} if ids else {}
    cent = Decimal('.01')
    for visit_id in sorted(counted, key=lambda vid: (counted[vid]['date'], vid)):
        visit = counted[visit_id]
        for (price, service_id), item_id in zip(visit['items'], visit['item_ids']):
            price = amount(price)
            base = (price * visit.get('ratio', Decimal(1))).quantize(cent, rounding=ROUND_HALF_UP)
            pay = rules.pay(service_id) if rules is not None else {'kind': 'percent', 'value': commission_rate}
            value = Decimal(str(pay['value']))
            if pay['kind'] == 'percent':
                total = (base * value / 100).quantize(cent, rounding=ROUND_HALF_UP)
            else:
                total = value if rules.currency == calc.currency else Decimal(0)
            db.add(SalaryCalculationLine(
                salary_calculation_id=calc.id, visit_id=visit_id, visit_item_id=item_id, service_id=service_id,
                service_name=names.get(service_id) or visit.get('name'), visit_date=visit['date'], currency=calc.currency,
                price=price, base=base, kind=pay['kind'], value=value, amount=total, marks=marks.get(visit_id, [])))
    db.flush()


@_exact_context
def calculate_salary(db: Session, employee_id: int, period_start: datetime,
                     period_end: datetime, calculated_by_id=None, notes=None, currency=None,
                     recount_accrued=False, dry_run=False):
    """dry_run (F3a): count, read the would-be total and lines, roll everything back; returns
    {'total': Decimal, 'lines': {visit_id: Decimal}} instead of the calculation."""
    employee = _lock_employee(db, employee_id)
    if not employee.is_active:
        raise PayrollError('payroll_employee_inactive')
    if period_start >= period_end:
        raise PayrollError('payroll_invalid_period')
    # the staff member's own salon (N3); rows from before that have only the owner's
    business_id = employee.business_id if employee.business_id is not None else employee.business_owner.business_id
    if business_id is None:
        raise PayrollError('payroll_business_missing')
    overlaps = db.query(SalaryCalculation).filter(SalaryCalculation.employee_id == employee_id,
        SalaryCalculation.period_start < period_end, SalaryCalculation.period_end > period_start).all()
    for old in overlaps:
        if old.currency is None or old.salary_period_id is None:
            raise PayrollError('payroll_legacy_review')
        _validate_calc(db, old)
        if old.period_start != period_start or old.period_end != period_end:
            raise PayrollError('payroll_period_overlap')
    anchors = db.query(SalaryPeriod).filter(SalaryPeriod.employee_id == employee_id,
        SalaryPeriod.period_start < period_end, SalaryPeriod.period_end > period_start).all()
    period = None
    for anchor in anchors:
        if anchor.business_id != business_id or anchor.period_start != period_start or anchor.period_end != period_end:
            raise PayrollError('payroll_period_overlap')
        period = anchor
    if period is not None:
        scheme_id, snapshot = period.scheme_id, period.rule_snapshot
    else:
        scheme_id, snapshot = _scheme_snapshot(db, employee_id, period_start, period_end)
    if period is None and snapshot is None and employee.base_salary_exact is None:
        raise PayrollError('payroll_legacy_review')
    if period is None and snapshot is not None:
        base = amount(snapshot['definition'].get('base_salary') or 0)
        base_currency = snapshot['currency'] if base else None
    else:
        base = amount(period.base_salary_exact if period else employee.base_salary_exact)
        base_currency = period.base_salary_currency if period else employee.base_salary_currency
    if base or base_currency is not None:
        valid_currency(base_currency)
    if period is None and snapshot is not None:
        commission_rate = _RulePay.default_rate(snapshot)
    else:
        commission_rate = rate(period.commission_percentage if period else employee.commission_percentage or 0)
    # One statement provides a coherent quote even if a reprice commits immediately afterwards.
    basis = period.revenue_basis if period else 'paid'
    rows = db.query(Visit.id.label('visit_id'), Visit.status, Visit.currency_snapshot, Visit.client_id, Visit.tip_amount,
        Visit.specialist_id, Visit.price.label('parent_price'), VisitItem.id.label('item_id'),
        Visit.service_id.label('parent_service'), VisitItem.service_id.label('item_service'),
        Visit.date_start, Visit.service_name,
        VisitItem.specialist_id.label('item_specialist'), VisitItem.price.label('item_price')).outerjoin(
        VisitItem, VisitItem.visit_id == Visit.id).filter(
        Visit.business_id == business_id, Visit.deleted_at.is_(None),
        Visit.date_start >= period_start, Visit.date_start < period_end,
        or_(Visit.items.any(VisitItem.specialist_id == employee.employee_user_id),
            and_(~Visit.items.any(), Visit.specialist_id == employee.employee_user_id))).order_by(Visit.id, VisitItem.id).all()
    visits = {}
    for row in rows:
        entry = visits.setdefault(row.visit_id, {'status': row.status, 'currency': row.currency_snapshot,
                                                 'client_id': row.client_id, 'specialist_id': row.specialist_id,
                                                 'tip': row.tip_amount, 'prices': [], 'all': [], 'items': [],
                                                 'date': row.date_start, 'name': row.service_name, 'item_ids': []})
        if row.item_id is None:
            entry['prices'].append(row.parent_price)
            entry['all'].append(row.parent_price)
            entry['items'].append((row.parent_price, row.parent_service))
            entry['item_ids'].append(None)
        else:
            entry['all'].append(row.item_price)
            if row.item_specialist == employee.employee_user_id:
                entry['prices'].append(row.item_price)
                entry['items'].append((row.item_price, row.item_service))
                entry['item_ids'].append(row.item_id)
    rule_visits = []
    gross = {}; invalid = []; flagged = {}
    for visit_id, visit in visits.items():
        if visit['status'] != 'completed':
            continue
        try:
            unit = valid_currency(visit['currency'])
            value = sum((amount(price) for price in visit['prices']), Decimal(0))
            whole = sum((amount(price) for price in visit['all']), Decimal(0))
            visit['share'] = (value, whole)
            own = value
            if basis == 'paid':
                value, flag = _paid_share(db, business_id, visit_id, visit, value, whole)
                if flag:
                    flagged.setdefault(unit, {}).setdefault(flag, []).append(visit_id)
            gross[unit] = gross.get(unit, Decimal(0)) + value
            visit['ratio'] = value / own if own else Decimal(0)
            if snapshot is not None:
                rule_visits.append((visit_id, unit, visit['items'], visit['ratio']))
        except PayrollError:
            invalid.append(visit_id)
    if invalid:
        raise PayrollError('payroll_visit_review', visit_ids=invalid)
    rules = None; applied = None; paid_by_rule = {}
    if snapshot is not None:
        own_services = sum(len(items) for _, _, items, _ in rule_visits)
        chosen, applied = _choose_rule(db, business_id, snapshot, period_start, period_end, gross, own_services)
        rules = _RulePay(db, chosen, {sid for _, _, items, _ in rule_visits for _, sid in items})
        commission_rate = _RulePay.default_rate(chosen)
        for visit_id, unit, items, ratio in rule_visits:
            paid_by_rule[unit] = paid_by_rule.get(unit, Decimal(0)) + _rule_commission(
                rules, unit, items, ratio, flagged, visit_id)
    units = set(gross)
    if base:
        units.add(base_currency)
    sales_share = period.sales_share if period is not None else _salon_sales_share(db, business_id)
    sales = _sales(db, business_id, employee.employee_user_id, period_start, period_end) if sales_share else {}
    if not units and len(sales) == 1:
        # only sales in the period: their currency is the calculation's
        units.update(sales)
    rule_definition = (snapshot or {}).get('definition') or {}
    if snapshot and snapshot.get('currency') and (rule_definition.get('attendance')
                                                          or Decimal(str(rule_definition.get('minimum') or 0)) > 0):
        # attendance pay and the minimum are owed in the rule's currency even without visits
        units.add(valid_currency(snapshot['currency']))
    elif not units and base_currency is not None:
        # A saved zero salary still proves its unit when there are no service amounts.
        units.add(valid_currency(base_currency))
    if currency is None:
        if len(units) != 1:
            raise PayrollError('payroll_currency_required', currencies=sorted(units))
        currency = units.pop()
    valid_currency(currency)
    if period is None:
        period = SalaryPeriod(business_id=business_id, employee_id=employee_id,
            period_start=period_start, period_end=period_end, base_salary_currency=base_currency,
            base_salary_exact=base, commission_percentage=commission_rate, created_by_id=calculated_by_id,
            materials_mode=_salon_materials_mode(db, business_id), tips_share=_salon_tips_share(db, business_id),
            sales_share=sales_share,
            scheme_id=scheme_id, rule_snapshot=snapshot)
        db.add(period); db.flush()
    calc = db.query(SalaryCalculation).filter(SalaryCalculation.salary_period_id == period.id,
        SalaryCalculation.currency == currency).populate_existing().with_for_update().first()
    if calc is not None and calc.status == 'accrued' and not (recount_accrued or dry_run):
        raise PayrollError('payroll_accrued')
    if calc is not None and not dry_run and _completed(db, calc):
        raise PayrollError('payroll_correction_required')
    if calc is not None and calc.status == 'accrued' and not dry_run:
        # recounted on purpose: a draft again, to be accrued anew
        calc.status = 'draft'; calc.accrued_at = None; calc.accrued_by_id = None
        calc.accrued_total = None; calc.accrued_lines = None
    if calc is None:
        calc = SalaryCalculation(employee_id=employee_id, period_start=period_start, period_end=period_end,
            salary_period_id=period.id, currency=currency, business_id_snapshot=business_id,
            calculated_by_id=calculated_by_id)
        db.add(calc)
    selected = [v for v in visits.values() if v['currency'] == currency]
    counted = {visit_id: visit for visit_id, visit in visits.items()
               if visit['currency'] == currency and visit['status'] == 'completed' and 'share' in visit}
    materials, foreign = _materials_cost(db, business_id, currency,
                                         {visit_id: visit['share'] for visit_id, visit in counted.items()})
    if foreign:
        flagged.setdefault(currency, {})['materials_currency'] = foreign
    elsewhere = sorted(sale_id for unit, rows in sales.items() if unit != currency for sale_id, _ in rows)
    if elsewhere:
        flagged.setdefault(currency, {})['sales_currency'] = elsewhere
    calc.total_visits = len(selected)
    calc.completed_visits = sum(v['status'] == 'completed' for v in selected)
    calc.cancelled_visits = sum(v['status'] == 'cancelled' for v in selected)
    revenue = amount(gross.get(currency, Decimal(0)))
    if rules is not None:
        commission = amount(paid_by_rule.get(currency, Decimal(0)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
    else:
        commission = _commission(revenue, commission_rate)
    _mirror(calc, 'total_revenue', revenue)
    _mirror(calc, 'commission_amount', commission)
    _mirror(calc, 'base_salary', base if currency == base_currency else Decimal(0))
    _mirror(calc, 'total_salary', calc.base_salary_exact + commission)
    if calc.id is None:
        _mirror(calc, 'adjustments_total', Decimal(0)); _mirror(calc, 'paid_amount', Decimal(0))
        _mirror(calc, 'total_with_adjustments', calc.total_salary_exact)
        calc.payment_status = 'unpaid'; calc.is_paid = False
    else:
        _sync(db, calc)
    found = flagged.get(currency, {})
    calc.warnings = {kind: sorted(found.get(kind, [])) for kind in PAYMENT_WARNINGS}
    calc.rule_applied = applied
    _write_lines(db, calc, counted, rules, commission_rate, found)
    _attendance_and_minimum(db, calc, period.rule_snapshot, business_id, employee.employee_user_id,
                            period_start, period_end, calculated_by_id)
    # tips before materials: the materials deduction may only take what the pay with tips leaves
    _tips_line(db, calc, period.tips_share, counted.values(), calculated_by_id)
    _sales_line(db, calc, period.sales_share, sales, calculated_by_id)
    _materials_line(db, calc, period.materials_mode, materials, commission_rate, calculated_by_id)
    if dry_run:
        from app.db.models.salary_calculation_line import SalaryCalculationLine
        db.flush()
        lines = {}
        for line in db.query(SalaryCalculationLine).filter(SalaryCalculationLine.salary_calculation_id == calc.id):
            lines[line.visit_id] = lines.get(line.visit_id, Decimal(0)) + amount(line.amount)
        result = {'total': amount(calc.total_with_adjustments_exact, signed=True), 'lines': lines}
        db.rollback()
        return result
    calc.notes = notes
    db.commit(); db.refresh(calc)
    return calc


@_exact_context
def accrue_salary(db: Session, salary_id: int, accrued_by_id=None):
    """F3a: keep the calculation's total and lines as accrued."""
    from app.db.models.salary_calculation_line import SalaryCalculationLine
    calc = _lock_calc(db, salary_id)
    if calc.status == 'accrued':
        raise PayrollError('payroll_already_accrued')
    lines = db.query(SalaryCalculationLine).filter(SalaryCalculationLine.salary_calculation_id == calc.id).order_by(
        SalaryCalculationLine.id).all()
    calc.accrued_lines = [{'visit_id': line.visit_id, 'visit_item_id': line.visit_item_id, 'amount': str(line.amount)}
                          for line in lines]
    calc.accrued_total = amount(calc.total_with_adjustments_exact, signed=True)
    calc.status = 'accrued'; calc.accrued_at = utcnow(); calc.accrued_by_id = accrued_by_id
    db.commit(); db.refresh(calc)
    return calc


@_exact_context
def salary_discrepancies(db: Session, salary_id: int):
    """F3a: a dry recount against the accrual, per visit (the sum of its lines) and in total."""
    calc = db.query(SalaryCalculation).filter(SalaryCalculation.id == salary_id).first()
    if calc is None:
        raise PayrollError('payroll_calculation_missing')
    if calc.status != 'accrued':
        raise PayrollError('payroll_not_accrued')
    before = {}
    for line in calc.accrued_lines or []:
        before[line['visit_id']] = before.get(line['visit_id'], Decimal(0)) + Decimal(line['amount'])
    accrued_total = amount(calc.accrued_total if calc.accrued_total is not None else calc.total_with_adjustments_exact,
                           signed=True)
    employee_id, start, end, currency = calc.employee_id, calc.period_start, calc.period_end, calc.currency
    db.rollback()
    now = calculate_salary(db, employee_id, start, end, currency=currency, dry_run=True)
    visits = []
    # a line whose visit was hard-deleted has no visit id - the total still shows it
    for visit_id in sorted((set(before) | set(now['lines'])) - {None}):
        old, new = before.get(visit_id), now['lines'].get(visit_id)
        if old is None:
            visits.append({'visit_id': visit_id, 'change': 'added', 'accrued': 0.0, 'now': float(new)})
        elif new is None:
            visits.append({'visit_id': visit_id, 'change': 'removed', 'accrued': float(old), 'now': 0.0})
        elif old != new:
            visits.append({'visit_id': visit_id, 'change': 'changed', 'accrued': float(old), 'now': float(new)})
    return {'changed': bool(visits) or now['total'] != accrued_total, 'accrued_total': float(accrued_total),
            'total_now': float(now['total']), 'visits': visits}
def get_salary_calculation(
    db: Session,
    salary_id: int,
    employee_id: Optional[int] = None
) -> Optional[SalaryCalculation]:
    query = db.query(SalaryCalculation).filter(SalaryCalculation.id == salary_id)
    if employee_id is not None:
        query = query.filter(SalaryCalculation.employee_id == employee_id)
    return query.options(
    ).first()
def list_salary_calculations(
    db: Session,
    employee_id: Optional[int] = None,
    is_paid: Optional[bool] = None,
    payment_status: Optional[str] = None,
    pagination: Optional[PaginationParams] = None
) -> Tuple[List[SalaryCalculation], int]:
    query = db.query(SalaryCalculation)
    if employee_id is not None:
        query = query.filter(SalaryCalculation.employee_id == employee_id)
    if is_paid is not None:
        query = query.filter(SalaryCalculation.is_paid == is_paid)
    if payment_status is not None:
        query = query.filter(SalaryCalculation.payment_status == payment_status)
    query = query.order_by(SalaryCalculation.calculated_at.desc())
    total = query.count()
    if pagination:
        query = query.offset(pagination.offset).limit(pagination.limit)
    items = query.all()
    return items, total
@_exact_context
def update_salary_calculation(db, salary_calculation, update):
    calc = _lock_calc(db, salary_calculation.id, known=False)
    data = update.model_dump(exclude_unset=True)
    if 'is_paid' in data and data['is_paid'] != calc.is_paid:
        raise PayrollError('payroll_legacy_review' if calc.currency is None else 'payroll_payment_required')
    if 'notes' in data:
        calc.notes = data['notes']
    db.commit(); db.refresh(calc)
    return calc


def _update_salary_payment_status(db, salary_calculation):
    _sync(db, salary_calculation)


@_exact_context
def create_salary_adjustment(db, salary_calculation_id, adjustment_in, created_by_id):
    calc = _lock_calc(db, salary_calculation_id)
    unit = getattr(adjustment_in, 'currency', None)
    if unit is not None and unit != calc.currency:
        raise PayrollError('payroll_currency_mismatch')
    value = amount(adjustment_in.amount, signed=True)
    row = SalaryAdjustment(salary_calculation_id=calc.id, type=adjustment_in.type,
        amount=float(value), amount_exact=value, currency=calc.currency,
        description=adjustment_in.description, created_by_id=created_by_id)
    db.add(row); db.flush(); _sync(db, calc)
    db.commit(); db.refresh(row)
    return row

def get_salary_adjustment(
    db: Session,
    adjustment_id: int,
    salary_calculation_id: Optional[int] = None
) -> Optional[SalaryAdjustment]:
    query = db.query(SalaryAdjustment).filter(SalaryAdjustment.id == adjustment_id)
    if salary_calculation_id is not None:
        query = query.filter(SalaryAdjustment.salary_calculation_id == salary_calculation_id)
    return query.first()
def list_salary_adjustments(
    db: Session,
    salary_calculation_id: int,
    adjustment_type: Optional[str] = None
) -> List[SalaryAdjustment]:
    query = db.query(SalaryAdjustment).filter(
        SalaryAdjustment.salary_calculation_id == salary_calculation_id
    )
    if adjustment_type:
        query = query.filter(SalaryAdjustment.type == adjustment_type)
    return query.order_by(SalaryAdjustment.created_at.desc()).all()
@_exact_context
def delete_salary_adjustment(db, adjustment_id, salary_calculation_id=None):
    row = get_salary_adjustment(db, adjustment_id, salary_calculation_id)
    if row is None:
        return False
    calc = _lock_calc(db, row.salary_calculation_id)
    if _completed(db, calc):
        raise PayrollError('payroll_correction_required')
    db.delete(row); db.flush(); _sync(db, calc); db.commit()
    return True


def _expense(db, calc, payment):
    from app.api.crud import crud_expense
    from app.db.models.expense_category import ExpenseCategory
    from app.schemas.expense import ExpenseCreate
    category = db.query(ExpenseCategory).filter(ExpenseCategory.is_system.is_(True),
        ExpenseCategory.code == 'salaries').first()
    expense = ExpenseCreate(business_id=calc.business_id_snapshot,
        category_id=category.id if category else None, amount=payment.amount_exact,
        currency=calc.currency, description=payment.notes, expense_date=payment.payment_date,
        payment_method=payment.payment_method or 'other')
    crud_expense.create_expense(db, expense, created_by_id=payment.created_by_id,
        source='salary_payment', employee_id=calc.employee_id, salary_payment_id=payment.id, commit=False)


@_exact_context
def _check_payment(db, calc, payment):
    if payment.currency != calc.currency:
        raise PayrollError('payroll_currency_mismatch')
    value = amount(payment.amount_exact)
    if value <= 0:
        raise PayrollError('payroll_invalid_amount')
    _sync(db, calc)
    if value > calc.total_with_adjustments_exact - calc.paid_amount_exact:
        raise PayrollError('payroll_payment_exceeds_remaining')


@_exact_context
def create_salary_payment(db, salary_calculation_id, payment_in, created_by_id, business_id=None):
    try:
        calc = _lock_calc(db, salary_calculation_id)
        if business_id is not None and business_id != calc.business_id_snapshot:
            raise PayrollError('payroll_business_mismatch')
        unit = getattr(payment_in, 'currency', None)
        if unit is not None and unit != calc.currency:
            raise PayrollError('payroll_currency_mismatch')
        value = amount(payment_in.amount)
        payment = SalaryPayment(salary_calculation_id=calc.id, amount=float(value), amount_exact=value,
            currency=calc.currency, payment_date=payment_in.payment_date,
            payment_method=payment_in.payment_method, status=payment_in.status,
            notes=payment_in.notes, created_by_id=created_by_id)
        _check_payment(db, calc, payment)
        db.add(payment); db.flush()
        if payment.status == 'completed':
            _expense(db, calc, payment)
        _sync(db, calc)
        db.commit(); db.refresh(payment)
        return payment
    except PayrollError:
        db.rollback()
        raise
    except Exception as exc:
        logger.error('Payroll transaction failed (%s)', type(exc).__name__)
        db.rollback()
        raise PayrollError('payroll_transaction_failed') from None

def get_salary_payment(
    db: Session,
    payment_id: int,
    salary_calculation_id: Optional[int] = None
) -> Optional[SalaryPayment]:
    query = db.query(SalaryPayment).filter(SalaryPayment.id == payment_id)
    if salary_calculation_id is not None:
        query = query.filter(SalaryPayment.salary_calculation_id == salary_calculation_id)
    return query.first()
def list_salary_payments(
    db: Session,
    salary_calculation_id: int,
    status: Optional[str] = None
) -> List[SalaryPayment]:
    query = db.query(SalaryPayment).filter(
        SalaryPayment.salary_calculation_id == salary_calculation_id
    )
    if status:
        query = query.filter(SalaryPayment.status == status)
    return query.order_by(SalaryPayment.payment_date.desc()).all()
@_exact_context
def update_salary_payment(db, payment, update):
    try:
        calc = _lock_calc(db, payment.salary_calculation_id)
        payment = db.query(SalaryPayment).filter(SalaryPayment.id == payment.id).populate_existing().with_for_update().one()
        data = update.model_dump(exclude_unset=True)
        if payment.status == 'completed':
            raise PayrollError('payroll_correction_required')
        if payment.currency != calc.currency or payment.amount_exact is None:
            raise PayrollError('payroll_legacy_review')
        if data.get('currency', calc.currency) != calc.currency:
            raise PayrollError('payroll_currency_mismatch')
        if 'amount' in data:
            value = amount(data.pop('amount'))
            payment.amount = float(value); payment.amount_exact = value
        target_status = data.pop('status', payment.status)
        data.pop('currency', None)
        for key, value in data.items():
            setattr(payment, key, value)
        _check_payment(db, calc, payment)
        payment.status = target_status
        db.flush()
        if payment.status == 'completed':
            _expense(db, calc, payment)
        _sync(db, calc); db.commit(); db.refresh(payment)
        return payment
    except PayrollError:
        db.rollback()
        raise
    except Exception as exc:
        logger.error('Payroll transaction failed (%s)', type(exc).__name__)
        db.rollback()
        raise PayrollError('payroll_transaction_failed') from None


@_exact_context
def reverse_salary_payment(db, payment, reason):
    """XT-1159: a completed payment is not edited; it is reversed. It stays as 'reversed' with the reason in
    its notes, its expense goes away and the period counts it as unpaid again."""
    from app.db.models.expense import Expense
    try:
        calc = _lock_calc(db, payment.salary_calculation_id)
        payment = db.query(SalaryPayment).filter(SalaryPayment.id == payment.id).populate_existing().with_for_update().one()
        if payment.status != 'completed':
            raise PayrollError('payroll_payment_not_completed')
        if payment.currency != calc.currency or payment.amount_exact is None:
            raise PayrollError('payroll_legacy_review')
        db.query(Expense).filter(Expense.salary_payment_id == payment.id).delete(synchronize_session=False)
        stamp = f'Reversed {utcnow():%Y-%m-%d}: {reason}'
        payment.notes = f'{payment.notes}\n{stamp}' if payment.notes else stamp
        payment.status = 'reversed'
        db.flush()
        _sync(db, calc); db.commit(); db.refresh(payment)
        return payment
    except PayrollError:
        db.rollback()
        raise
    except Exception as exc:
        logger.error('Payroll transaction failed (%s)', type(exc).__name__)
        db.rollback()
        raise PayrollError('payroll_transaction_failed') from None


@_exact_context
def delete_salary_payment(db, payment_id, salary_calculation_id=None):
    payment = get_salary_payment(db, payment_id, salary_calculation_id)
    if payment is None:
        return False
    calc = _lock_calc(db, payment.salary_calculation_id)
    payment = db.query(SalaryPayment).filter(SalaryPayment.id == payment.id).populate_existing().with_for_update().one()
    if payment.status == 'completed':
        raise PayrollError('payroll_correction_required')
    if payment.currency != calc.currency or payment.amount_exact is None:
        raise PayrollError('payroll_legacy_review')
    db.delete(payment); db.flush(); _sync(db, calc); db.commit()
    return True

def get_current_unpaid_salary(
    db: Session,
    employee_user_id: Optional[int] = None,
    employee_id: Optional[int] = None,
    currency: Optional[str] = None
) -> Optional[SalaryCalculation]:
    if employee_id is not None:
        target_employee_id = employee_id
    elif employee_user_id is not None:
        employee = crud_employee.get_employee_by_user_id(db, employee_user_id)
        if not employee:
            return None
        target_employee_id = employee.id
    else:
        return None
    query = db.query(SalaryCalculation).filter(
        and_(
            SalaryCalculation.employee_id == target_employee_id,
            SalaryCalculation.payment_status.in_(['unpaid', 'partial'])
        )
    )
    if currency is not None:
        query = query.filter(SalaryCalculation.currency == valid_currency(currency))
    units = {row[0] for row in query.with_entities(SalaryCalculation.currency).distinct().all()}
    if currency is None and len(units) > 1:
        raise PayrollError('payroll_currency_required', currencies=sorted(str(unit) for unit in units))
    return query.order_by(SalaryCalculation.calculated_at.desc()).first()
def get_salary_history(
    db: Session,
    employee_user_id: int,
    limit: int = 10
) -> List[SalaryCalculation]:
    employee = crud_employee.get_employee_by_user_id(db, employee_user_id)
    if not employee:
        return []
    return db.query(SalaryCalculation).filter(
        SalaryCalculation.employee_id == employee.id
    ).order_by(SalaryCalculation.calculated_at.desc()).limit(limit).all()
