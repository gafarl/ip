"""Customer accounts (core.organisations), contacts, addresses and customer 360."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm import normalise, scoping
from gbo_api.modules.crm.common import employee_refs, require_assignable_employee, require_territory
from gbo_api.modules.crm.duplicates import (
    Candidate,
    MatchKeys,
    find_organisation_matches,
    lock_keys,
)
from gbo_api.modules.crm.models import (
    Activity,
    Address,
    Contact,
    Lead,
    Organisation,
    OrganisationRole,
    OrganisationTerritory,
)
from gbo_api.modules.crm.schemas import (
    AddressCreate,
    AddressOut,
    ContactCreate,
    ContactOut,
    ContactPatch,
    EmployeeRef,
    OrganisationCreate,
    OrganisationOut,
    OrganisationPatch,
)
from gbo_api.modules.identity.principal import Principal
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import ApiError, conflict, forbidden, not_found
from gbo_api.shared.pagination import PageParams

READ = "crm.organisations.read"
MANAGE = "crm.organisations.manage"
ASSIGN = "crm.leads.assign"

_AUDITED = (
    "legal_name",
    "organisation_type",
    "status",
    "phone",
    "email",
    "gstin",
    "notes",
    "account_owner_id",
    "country_code",
)
# Sections of the customer 360 that later phases fill in (build prompt section 8B).
NOT_YET_AVAILABLE = [
    # Dispatches, shipments and delivery claims (phase 4) are reached from each sales order.
    "Tally invoices, receipts and outstanding (phase 5)",
    "support cases, farmer and farm records (phase 6)",
]


def possible_duplicate_error(candidates: list[Candidate], message: str) -> ApiError:
    return conflict(
        message,
        "POSSIBLE_DUPLICATE",
        details={
            "possible_matches": [
                {
                    "organisation_id": str(c.organisation_id) if c.organisation_id else None,
                    "lead_id": str(c.lead_id) if c.lead_id else None,
                    "label": c.label,
                    "match_reason": ", ".join(sorted(c.reasons)),
                }
                for c in candidates
            ]
        },
    )


def _snapshot(org: Organisation) -> dict[str, Any]:
    data = {f: getattr(org, f) for f in _AUDITED}
    data["roles"] = sorted(r.role_code for r in org.roles)
    data["territory_id"] = org.sales_territory_id
    return data


def org_out(org: Organisation, owners: dict[uuid.UUID, EmployeeRef]) -> OrganisationOut:
    return OrganisationOut(
        id=org.id,
        organisation_code=org.organisation_code,
        name=org.legal_name,
        organisation_type=org.organisation_type,
        roles=[r.role_code for r in org.roles],
        phone=org.phone,
        email=org.email,
        gstin=org.gstin,
        country_code=org.country_code,
        territory_id=org.sales_territory_id,
        notes=org.notes,
        status=org.status,
        owner=owners.get(org.account_owner_id) if org.account_owner_id else None,
        created_at=org.created_at,
        updated_at=org.updated_at,
        version=org.row_version,
    )


def orgs_out(session: Session, orgs: list[Organisation]) -> list[OrganisationOut]:
    owners = employee_refs(session, (o.account_owner_id for o in orgs))
    return [org_out(o, owners) for o in orgs]


def one_out(session: Session, org: Organisation) -> OrganisationOut:
    return orgs_out(session, [org])[0]


def contact_out(c: Contact) -> ContactOut:
    return ContactOut(
        id=c.id,
        organisation_id=c.organisation_id,
        name=c.full_name,
        designation=c.designation,
        phone=c.phone,
        whatsapp=c.whatsapp_phone,
        email=c.email,
        is_primary=c.is_primary,
        is_active=c.is_active,
        preferred_language=c.preferred_language,
        whatsapp_opt_in=c.whatsapp_opt_in_at is not None,
        whatsapp_opt_in_at=c.whatsapp_opt_in_at,
        whatsapp_opt_in_source=c.whatsapp_opt_in_source,
        version=c.row_version,
    )


def address_out(a: Address) -> AddressOut:
    return AddressOut(
        id=a.id,
        organisation_id=a.organisation_id,
        address_type=a.address_type,
        label=a.label,
        line1=a.line1,
        line2=a.line2,
        village_city=a.village_city,
        district=a.district,
        state_region=a.state_region,
        postal_code=a.postal_code,
        country_code=a.country_code,
        gst_state_code=a.gst_state_code,
        is_default=a.is_default,
        is_active=a.is_active,
        version=a.row_version,
    )


def _load(session: Session, org_id: uuid.UUID, *, lock: bool = False) -> Organisation:
    query = (
        select(Organisation)
        .where(Organisation.id == org_id)
        .options(selectinload(Organisation.roles), selectinload(Organisation.territories))
    )
    if lock:
        query = query.with_for_update(of=Organisation)
    org = session.scalars(query).first()
    if org is None:
        raise not_found("Organisation not found.")
    return org


def get_organisation(
    session: Session, principal: Principal, org_id: uuid.UUID, permission: str = READ
) -> Organisation:
    org = _load(session, org_id)
    scoping.require_organisation(session, principal, permission, org)
    return org


def list_organisations(
    session: Session,
    principal: Principal,
    page: PageParams,
    *,
    q: str | None,
    organisation_type: str | None,
    status: str | None,
) -> tuple[list[Organisation], int]:
    query = select(Organisation).where(scoping.organisation_filter(session, principal, READ))
    if q:
        like = f"%{q.strip()}%"
        conditions = [
            Organisation.legal_name.ilike(like),
            Organisation.organisation_code.ilike(like),
            Organisation.email_normalised == normalise.email(q),
            Organisation.gstin == normalise.gstin(q),
        ]
        phone = normalise.phone(q)
        if phone:
            conditions.append(Organisation.phone_normalised == phone)
            conditions.append(
                Organisation.id.in_(
                    select(Contact.organisation_id).where(
                        or_(Contact.phone_normalised == phone, Contact.whatsapp_normalised == phone)
                    )
                )
            )
        query = query.where(or_(*conditions))
    if organisation_type:
        query = query.where(Organisation.organisation_type == organisation_type)
    if status:
        query = query.where(Organisation.status == status)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.options(selectinload(Organisation.roles), selectinload(Organisation.territories))
        .order_by(Organisation.legal_name, Organisation.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def _apply_keys(org: Organisation) -> None:
    org.name_normalised = normalise.organisation_name(org.legal_name)
    org.phone_normalised = normalise.phone(org.phone)
    org.email_normalised = normalise.email(org.email)
    org.gstin = normalise.gstin(org.gstin)


def _keys(org: Organisation) -> MatchKeys:
    return MatchKeys.of(
        phones=[org.phone_normalised],
        emails=[org.email_normalised],
        gstins=[org.gstin],
        names=[org.name_normalised],
    )


def _set_territory(org: Organisation, territory_id: uuid.UUID | None) -> None:
    org.territories = [t for t in org.territories if t.assignment_type != "sales"]
    if territory_id is not None:
        org.territories.append(
            OrganisationTerritory(territory_id=territory_id, assignment_type="sales")
        )


def build_organisation(
    session: Session,
    principal: Principal,
    data: OrganisationCreate,
    *,
    owner_id: uuid.UUID | None,
    status: str = "active",
) -> Organisation:
    """Create (without duplicate checks) and audit. Callers check duplicates first."""
    if data.territory_id is not None:
        require_territory(session, data.territory_id)
    org = Organisation(
        legal_name=data.name,
        organisation_type=data.organisation_type,
        phone=data.phone,
        email=str(data.email) if data.email else None,
        gstin=data.gstin,
        country_code=data.country_code,
        notes=data.notes,
        status=status,
        account_owner_id=owner_id,
        created_by=principal.employee_id,
        updated_by=principal.employee_id,
    )
    _apply_keys(org)
    roles = set(data.roles) or {"customer"}
    org.roles = [OrganisationRole(role_code=code) for code in sorted(roles)]
    org.territories = []
    _set_territory(org, data.territory_id)
    session.add(org)
    session.flush()
    audit.record(
        session,
        entity="core.organisations",
        action="insert",
        record_id=org.id,
        actor_employee_id=principal.employee_id,
        new=_snapshot(org),
    )
    return org


def organisation_keys(data: OrganisationCreate) -> MatchKeys:
    return MatchKeys.of(
        phones=[normalise.phone(data.phone)],
        emails=[normalise.email(str(data.email) if data.email else None)],
        gstins=[normalise.gstin(data.gstin)],
        names=[normalise.organisation_name(data.name)],
    )


def create_organisation(
    session: Session,
    principal: Principal,
    data: OrganisationCreate,
    *,
    acknowledge_duplicates: bool,
) -> Organisation:
    keys = organisation_keys(data)
    lock_keys(session, keys)
    matches = find_organisation_matches(session, keys)
    if matches and not acknowledge_duplicates:
        raise possible_duplicate_error(
            matches,
            "This looks like an existing customer account. Review the matches, or resend with "
            "acknowledge_duplicates=true if it is genuinely a different organisation.",
        )
    org = build_organisation(session, principal, data, owner_id=principal.employee_id)
    if matches:
        audit.record(
            session,
            entity="core.organisations",
            action="access",
            record_id=org.id,
            actor_employee_id=principal.employee_id,
            new={"possible_duplicates": sorted(str(m.organisation_id) for m in matches)},
            reason="Created despite possible duplicates (acknowledged by user)",
        )
    return org


def update_organisation(
    session: Session,
    principal: Principal,
    org_id: uuid.UUID,
    data: OrganisationPatch,
    if_match: str | None,
) -> Organisation:
    org = _load(session, org_id, lock=True)
    scoping.require_organisation(session, principal, MANAGE, org)
    check_if_match(if_match, org.row_version)
    before = _snapshot(org)
    fields = data.model_fields_set

    if "owner_id" in fields:
        if not principal.has_permission(ASSIGN):
            raise forbidden("You cannot change the account owner.")
        if data.owner_id is not None:
            require_assignable_employee(session, data.owner_id, "owner_id")
        org.account_owner_id = data.owner_id
    if "territory_id" in fields:
        if data.territory_id is not None:
            require_territory(session, data.territory_id)
        _set_territory(org, data.territory_id)
    if "name" in fields and data.name is not None:
        org.legal_name = data.name
    if "organisation_type" in fields and data.organisation_type is not None:
        org.organisation_type = data.organisation_type
    if "status" in fields and data.status is not None:
        org.status = data.status
    if "phone" in fields:
        org.phone = data.phone
    if "email" in fields:
        org.email = str(data.email) if data.email else None
    if "gstin" in fields:
        org.gstin = data.gstin
    if "notes" in fields:
        org.notes = data.notes
    _apply_keys(org)

    changed_keys = {"phone", "email", "gstin", "name"} & fields
    if changed_keys:
        keys = _keys(org)
        lock_keys(session, keys)
        others = [
            m for m in find_organisation_matches(session, keys) if m.organisation_id != org.id
        ]
        if others:
            raise possible_duplicate_error(
                others, "These details already belong to another customer account."
            )

    org.updated_by = principal.employee_id
    old, new = audit.diff(before, _snapshot(org))
    if new:
        session.flush()
        audit.record(
            session,
            entity="core.organisations",
            action="status_change" if set(new) == {"status"} else "update",
            record_id=org.id,
            actor_employee_id=principal.employee_id,
            old=old,
            new=new,
        )
    return org


# --- contacts ---------------------------------------------------------------------------
def list_contacts(session: Session, org_id: uuid.UUID) -> list[Contact]:
    return list(
        session.scalars(
            select(Contact)
            .where(Contact.organisation_id == org_id)
            .order_by(Contact.is_active.desc(), Contact.is_primary.desc(), Contact.full_name)
        )
    )


def _clear_primary(session: Session, org_id: uuid.UUID, keep: uuid.UUID | None) -> None:
    query = (
        update(Contact)
        .where(Contact.organisation_id == org_id, Contact.is_primary)
        .values(is_primary=False, row_version=Contact.row_version + 1)
        .execution_options(synchronize_session="fetch")
    )
    if keep is not None:
        query = query.where(Contact.id != keep)
    session.execute(query)


def add_contact(
    session: Session, principal: Principal, org: Organisation, data: ContactCreate
) -> Contact:
    has_primary = session.scalar(
        select(func.count())
        .select_from(Contact)
        .where(Contact.organisation_id == org.id, Contact.is_primary, Contact.is_active)
    )
    is_primary = data.is_primary or not has_primary
    if is_primary:
        _clear_primary(session, org.id, None)
    contact = Contact(
        organisation_id=org.id,
        full_name=data.name,
        designation=data.designation,
        phone=data.phone,
        phone_normalised=normalise.phone(data.phone),
        whatsapp_phone=data.whatsapp,
        whatsapp_normalised=normalise.phone(data.whatsapp),
        email=str(data.email) if data.email else None,
        email_normalised=normalise.email(str(data.email) if data.email else None),
        preferred_language=data.preferred_language,
        is_primary=is_primary,
        is_active=True,
    )
    if data.whatsapp_opt_in:
        _set_opt_in(contact, principal, True, data.whatsapp_opt_in_source)
    session.add(contact)
    session.flush()
    audit.record(
        session,
        entity="core.contacts",
        action="insert",
        record_id=contact.id,
        actor_employee_id=principal.employee_id,
        new=_contact_snapshot(contact),
    )
    return contact


def find_contact(session: Session, org_id: uuid.UUID, keys: MatchKeys) -> Contact | None:
    """An active contact of this organisation sharing a phone or email."""
    conditions = []
    if keys.phones:
        conditions += [
            Contact.phone_normalised.in_(keys.phones),
            Contact.whatsapp_normalised.in_(keys.phones),
        ]
    if keys.emails:
        conditions.append(Contact.email_normalised.in_(keys.emails))
    if not conditions:
        return None
    return session.scalars(
        select(Contact)
        .where(Contact.organisation_id == org_id, Contact.is_active, or_(*conditions))
        .order_by(Contact.is_primary.desc())
    ).first()


def _set_opt_in(contact: Contact, principal: Principal, opted_in: bool, source: str | None) -> None:
    """WhatsApp opt-in: who recorded it, when and how it was given. Needs a number."""
    if not opted_in:
        contact.whatsapp_opt_in_at = None
        contact.whatsapp_opt_in_by = None
        contact.whatsapp_opt_in_source = None
        return
    if not contact.whatsapp_phone:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Add a WhatsApp number before recording opt-in.",
            details={"field": "whatsapp_opt_in"},
        )
    if contact.whatsapp_opt_in_at is None:
        contact.whatsapp_opt_in_at = datetime.now(UTC)
        contact.whatsapp_opt_in_by = principal.employee_id
    if source is not None:
        contact.whatsapp_opt_in_source = source


def _contact_snapshot(c: Contact) -> dict[str, Any]:
    return {
        "organisation_id": c.organisation_id,
        "full_name": c.full_name,
        "designation": c.designation,
        "phone": c.phone,
        "whatsapp_phone": c.whatsapp_phone,
        "email": c.email,
        "preferred_language": c.preferred_language,
        "is_primary": c.is_primary,
        "is_active": c.is_active,
        "whatsapp_opt_in_at": c.whatsapp_opt_in_at,
        "whatsapp_opt_in_source": c.whatsapp_opt_in_source,
    }


def update_contact(
    session: Session,
    principal: Principal,
    contact_id: uuid.UUID,
    data: ContactPatch,
    if_match: str | None,
) -> Contact:
    contact = session.get(Contact, contact_id, with_for_update=True)
    if contact is None:
        raise not_found("Contact not found.")
    org = _load(session, contact.organisation_id)
    scoping.require_organisation(session, principal, MANAGE, org)
    check_if_match(if_match, contact.row_version)
    before = _contact_snapshot(contact)
    fields = data.model_fields_set
    if "name" in fields and data.name is not None:
        contact.full_name = data.name
    if "designation" in fields:
        contact.designation = data.designation
    if "phone" in fields:
        contact.phone = data.phone
        contact.phone_normalised = normalise.phone(data.phone)
    if "whatsapp" in fields:
        changed = normalise.phone(data.whatsapp) != contact.whatsapp_normalised
        contact.whatsapp_phone = data.whatsapp
        contact.whatsapp_normalised = normalise.phone(data.whatsapp)
        if changed:  # consent was given for the old number
            _set_opt_in(contact, principal, False, None)
    if "whatsapp_opt_in" in fields and data.whatsapp_opt_in is not None:
        _set_opt_in(contact, principal, data.whatsapp_opt_in, data.whatsapp_opt_in_source)
    if "email" in fields:
        contact.email = str(data.email) if data.email else None
        contact.email_normalised = normalise.email(contact.email)
    if "preferred_language" in fields:
        contact.preferred_language = data.preferred_language
    if "is_active" in fields and data.is_active is not None:
        contact.is_active = data.is_active
        if not data.is_active:
            contact.is_primary = False
    if data.is_primary:
        if not contact.is_active:
            raise ApiError(422, "VALIDATION_ERROR", "An inactive contact cannot be primary.")
        _clear_primary(session, contact.organisation_id, contact.id)
        contact.is_primary = True
    elif "is_primary" in fields:
        contact.is_primary = False
    old, new = audit.diff(before, _contact_snapshot(contact))
    if new:
        session.flush()
        audit.record(
            session,
            entity="core.contacts",
            action="update",
            record_id=contact.id,
            actor_employee_id=principal.employee_id,
            old=old,
            new=new,
        )
    return contact


# --- addresses ---------------------------------------------------------------------------
def list_addresses(session: Session, org_id: uuid.UUID) -> list[Address]:
    return list(
        session.scalars(
            select(Address)
            .where(Address.organisation_id == org_id)
            .order_by(Address.is_active.desc(), Address.address_type, Address.is_default.desc())
        )
    )


def add_address(
    session: Session, principal: Principal, org: Organisation, data: AddressCreate
) -> Address:
    if data.is_default:
        session.execute(
            update(Address)
            .where(
                Address.organisation_id == org.id,
                Address.address_type == data.address_type,
                Address.is_default,
            )
            .values(is_default=False, row_version=Address.row_version + 1)
            .execution_options(synchronize_session="fetch")
        )
    address = Address(organisation_id=org.id, is_active=True, **data.model_dump())
    session.add(address)
    session.flush()
    audit.record(
        session,
        entity="core.addresses",
        action="insert",
        record_id=address.id,
        actor_employee_id=principal.employee_id,
        new=data.model_dump(),
    )
    return address


# --- customer 360 -------------------------------------------------------------------------
def leads_for(session: Session, org_id: uuid.UUID) -> list[Lead]:
    return list(
        session.scalars(
            select(Lead)
            .where(or_(Lead.organisation_id == org_id, Lead.matched_organisation_id == org_id))
            .order_by(Lead.created_at.desc())
        )
    )


def activities_for(session: Session, org_id: uuid.UUID, limit: int = 100) -> list[Activity]:
    return list(
        session.scalars(
            select(Activity)
            .where(Activity.organisation_id == org_id)
            .order_by(func.coalesce(Activity.occurred_at, Activity.created_at).desc())
            .limit(limit)
        )
    )
