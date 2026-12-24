"""Payroll rules, schemes and the employee's scheme from a date (F1.2a, planned schemes F1.2b). Owner-level."""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from sqlalchemy.orm import Session

from app.api import deps
from app.api.core.clock import utcnow
from app.api.core.i18n import _
from app.api.core.notification_access import section_business_id
from app.db.models.employee import Employee
from app.db.models.payroll_rule import EmployeePayrollScheme, PayrollRule, PayrollScheme
from app.db.models.salary_period import SalaryPeriod
from app.db.models.service import Service
from app.db.models.user import User
from app.schemas.payroll_rules import (AdjustmentTemplateIn, AdjustmentTemplateOut, AssignmentIn, AssignmentOut, RuleIn,
                                      RuleOut, SchemeIn, SchemeOut)

router = APIRouter()
employee_router = APIRouter()


def _salon(db, current_user, locale, level="view"):
    # the owner, or a staff member whose role opens "payroll" at this level (W51)
    return section_business_id(db, current_user, locale, "payroll", level)


def _not_own(db, current_user, employee, locale):
    """Nobody puts themselves on a payroll scheme (W51): a payroll role pays the others."""
    from app.api.core.permissions import get_staff_record
    staff = get_staff_record(db, current_user)
    if staff is not None and staff.id == employee.id:
        raise HTTPException(403, detail=_('not_allowed', locale))


def _conflict(code, locale):
    return HTTPException(409, detail={'code': code, 'message': _(code, locale)})


def _invalid(code, locale):
    return HTTPException(422, detail={'code': code, 'message': _(code, locale)})


def _rule(db, business_id, rule_id, locale):
    rule = db.query(PayrollRule).filter(PayrollRule.id == rule_id, PayrollRule.business_id == business_id,
                                        PayrollRule.archived_at.is_(None)).first()
    if rule is None:
        raise HTTPException(404, detail=_('payroll_rule_not_found', locale))
    return rule


def _check_services(db, business_id, payload: RuleIn, locale):
    wanted = {item.service_id for item in payload.definition.overrides if item.service_id}
    if wanted:
        found = {row.id for row in db.query(Service.id).filter(Service.id.in_(wanted), Service.business_id == business_id)}
        if found != wanted:
            raise _invalid('payroll_rule_service_unknown', locale)


def _store(rule: PayrollRule, payload: RuleIn):
    rule.name = payload.name
    rule.currency = payload.currency
    rule.definition = payload.definition.model_dump(mode='json')


@router.get('/rules', response_model=list[RuleOut], summary="The salon's payroll rules")
def list_rules(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
               locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale)
    return db.query(PayrollRule).filter(PayrollRule.business_id == business_id,
                                        PayrollRule.archived_at.is_(None)).order_by(PayrollRule.id).all()


@router.post('/rules', response_model=RuleOut, status_code=201, summary='Create a payroll rule')
def create_rule(payload: RuleIn, db: Session = Depends(deps.get_db),
                current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale, "edit")
    _check_services(db, business_id, payload, locale)
    rule = PayrollRule(business_id=business_id)
    _store(rule, payload)
    db.add(rule)
    db.commit(); db.refresh(rule)
    return rule


@router.put('/rules/{rule_id}', response_model=RuleOut,
            summary='Change a payroll rule; periods already counted keep their snapshot')
def update_rule(payload: RuleIn, rule_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale, "edit")
    rule = _rule(db, business_id, rule_id, locale)
    _check_services(db, business_id, payload, locale)
    _store(rule, payload)
    rule.updated_at = utcnow()
    db.commit(); db.refresh(rule)
    return rule


@router.delete('/rules/{rule_id}', status_code=204, summary='Archive a payroll rule no scheme uses')
def archive_rule(rule_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                 current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale, "edit")
    rule = _rule(db, business_id, rule_id, locale)
    live = db.query(PayrollScheme.rule_id, PayrollScheme.steps).filter(PayrollScheme.business_id == business_id,
                                                                       PayrollScheme.archived_at.is_(None)).all()
    if any(row.rule_id == rule.id or any(step['rule_id'] == rule.id for step in row.steps or []) for row in live):
        raise _conflict('payroll_rule_in_use', locale)
    rule.archived_at = utcnow()
    db.commit()
    return Response(status_code=204)


@router.get('/schemes', response_model=list[SchemeOut], summary="The salon's payroll schemes")
def list_schemes(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                 locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale)
    return db.query(PayrollScheme).filter(PayrollScheme.business_id == business_id,
                                          PayrollScheme.archived_at.is_(None)).order_by(PayrollScheme.id).all()


def _steps(db, business_id, payload: SchemeIn, locale):
    """The criteria's rules must be this salon's and carry no base salary, attendance pay or minimum: those come
    from the scheme's default rule (Altegio's example: "revenue above N - 40 %, else base + 35 %")."""
    for step in payload.steps:
        rule = _rule(db, business_id, step.rule_id, locale)
        definition = rule.definition
        if (Decimal(str(definition.get('base_salary') or 0)) > 0 or Decimal(str(definition.get('minimum') or 0)) > 0
                or definition.get('attendance')):
            raise _invalid('payroll_step_rule_base_salary', locale)
    return [step.model_dump(mode='json') for step in payload.steps]


@router.post('/schemes', response_model=SchemeOut, status_code=201, summary='Create a payroll scheme')
def create_scheme(payload: SchemeIn, db: Session = Depends(deps.get_db),
                  current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale, "edit")
    rule = _rule(db, business_id, payload.rule_id, locale)
    scheme = PayrollScheme(business_id=business_id, name=payload.name, kind=payload.kind, rule_id=rule.id,
                           steps=_steps(db, business_id, payload, locale))
    db.add(scheme)
    db.commit(); db.refresh(scheme)
    return scheme


def _scheme(db, business_id, scheme_id, locale):
    scheme = db.query(PayrollScheme).filter(PayrollScheme.id == scheme_id, PayrollScheme.business_id == business_id,
                                            PayrollScheme.archived_at.is_(None)).first()
    if scheme is None:
        raise HTTPException(404, detail=_('payroll_scheme_not_found', locale))
    return scheme


@router.put('/schemes/{scheme_id}', response_model=SchemeOut, summary='Change a payroll scheme')
def update_scheme(payload: SchemeIn, scheme_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                  current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale, "edit")
    scheme = _scheme(db, business_id, scheme_id, locale)
    scheme.rule_id = _rule(db, business_id, payload.rule_id, locale).id
    scheme.steps = _steps(db, business_id, payload, locale)
    scheme.kind = payload.kind
    scheme.name = payload.name
    db.commit(); db.refresh(scheme)
    return scheme


@router.delete('/schemes/{scheme_id}', status_code=204, summary='Archive a payroll scheme nobody is on')
def archive_scheme(scheme_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                   current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale, "edit")
    scheme = _scheme(db, business_id, scheme_id, locale)
    if db.query(EmployeePayrollScheme.id).filter(EmployeePayrollScheme.scheme_id == scheme.id).first():
        raise _conflict('payroll_scheme_in_use', locale)
    scheme.archived_at = utcnow()
    db.commit()
    return Response(status_code=204)


def _employee(db, business_id, employee_id, locale):
    employee = db.query(Employee).join(User, User.id == Employee.business_owner_id).filter(
        Employee.id == employee_id, User.business_id == business_id).first()
    if employee is None:
        raise HTTPException(404, detail=_('employee_not_found', locale))
    return employee


@employee_router.get('/{employee_id}/payroll-schemes', response_model=list[AssignmentOut],
                     summary="The employee's payroll schemes by date")
def list_assignments(employee_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                     current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    employee = _employee(db, _salon(db, current_user, locale), employee_id, locale)
    return db.query(EmployeePayrollScheme).filter(EmployeePayrollScheme.employee_id == employee.id).order_by(
        EmployeePayrollScheme.valid_from).all()


@employee_router.post('/{employee_id}/payroll-schemes', response_model=AssignmentOut, status_code=201,
                      summary='Put the employee on a payroll scheme from a date')
def create_assignment(payload: AssignmentIn, employee_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                      current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    business_id = _salon(db, current_user, locale, "edit")
    employee = _employee(db, business_id, employee_id, locale)
    _not_own(db, current_user, employee, locale)
    scheme = _scheme(db, business_id, payload.scheme_id, locale)
    if db.query(EmployeePayrollScheme.id).filter(EmployeePayrollScheme.employee_id == employee.id,
                                                 EmployeePayrollScheme.valid_from == payload.valid_from).first():
        raise _conflict('payroll_scheme_date_taken', locale)
    # a period already counted after this date would no longer match its scheme
    if db.query(SalaryPeriod.id).filter(SalaryPeriod.employee_id == employee.id,
                                        SalaryPeriod.period_end > payload.valid_from).first():
        raise _conflict('payroll_scheme_after_counted', locale)
    assignment = EmployeePayrollScheme(employee_id=employee.id, scheme_id=scheme.id, valid_from=payload.valid_from,
                                       created_by_id=current_user.id)
    db.add(assignment)
    db.commit(); db.refresh(assignment)
    return assignment


@employee_router.delete('/{employee_id}/payroll-schemes/{assignment_id}', status_code=204,
                        summary='Remove a scheme assignment no counted period depends on')
def delete_assignment(employee_id: int = Path(gt=0), assignment_id: int = Path(gt=0),
                      db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                      locale: str = Depends(deps.get_locale)):
    employee = _employee(db, _salon(db, current_user, locale, "edit"), employee_id, locale)
    _not_own(db, current_user, employee, locale)
    assignment = db.query(EmployeePayrollScheme).filter(EmployeePayrollScheme.id == assignment_id,
                                                        EmployeePayrollScheme.employee_id == employee.id).first()
    if assignment is None:
        raise HTTPException(404, detail=_('payroll_scheme_not_found', locale))
    if db.query(SalaryPeriod.id).filter(SalaryPeriod.employee_id == employee.id,
                                        SalaryPeriod.period_end > assignment.valid_from).first():
        raise _conflict('payroll_scheme_after_counted', locale)
    db.delete(assignment)
    db.commit()
    return Response(status_code=204)


def _template(db, business_id, template_id, locale):
    from app.db.models.salary_adjustment_template import SalaryAdjustmentTemplate
    template = db.query(SalaryAdjustmentTemplate).filter(
        SalaryAdjustmentTemplate.id == template_id, SalaryAdjustmentTemplate.business_id == business_id,
        SalaryAdjustmentTemplate.archived_at.is_(None)).first()
    if template is None:
        raise HTTPException(404, detail=_('payroll_template_not_found', locale))
    return template


@router.get('/adjustment-templates', response_model=list[AdjustmentTemplateOut],
            summary="The salon's bonus and deduction templates (F3b)")
def list_templates(db: Session = Depends(deps.get_db), current_user: User = Depends(deps.get_current_user),
                   locale: str = Depends(deps.get_locale)):
    from app.db.models.salary_adjustment_template import SalaryAdjustmentTemplate
    business_id = _salon(db, current_user, locale)
    return db.query(SalaryAdjustmentTemplate).filter(SalaryAdjustmentTemplate.business_id == business_id,
                                                     SalaryAdjustmentTemplate.archived_at.is_(None)).order_by(
        SalaryAdjustmentTemplate.id).all()


@router.post('/adjustment-templates', response_model=AdjustmentTemplateOut, status_code=201,
             summary='Create a bonus or deduction template')
def create_template(payload: AdjustmentTemplateIn, db: Session = Depends(deps.get_db),
                    current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    from app.db.models.salary_adjustment_template import SalaryAdjustmentTemplate
    template = SalaryAdjustmentTemplate(business_id=_salon(db, current_user, locale, "edit"), **payload.model_dump())
    db.add(template)
    db.commit(); db.refresh(template)
    return template


@router.put('/adjustment-templates/{template_id}', response_model=AdjustmentTemplateOut,
            summary='Change a bonus or deduction template')
def update_template(payload: AdjustmentTemplateIn, template_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                    current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    template = _template(db, _salon(db, current_user, locale, "edit"), template_id, locale)
    for field, value in payload.model_dump().items():
        setattr(template, field, value)
    db.commit(); db.refresh(template)
    return template


@router.delete('/adjustment-templates/{template_id}', status_code=204, summary='Archive a bonus or deduction template')
def archive_template(template_id: int = Path(gt=0), db: Session = Depends(deps.get_db),
                     current_user: User = Depends(deps.get_current_user), locale: str = Depends(deps.get_locale)):
    template = _template(db, _salon(db, current_user, locale, "edit"), template_id, locale)
    template.archived_at = utcnow()
    db.commit()
    return Response(status_code=204)
