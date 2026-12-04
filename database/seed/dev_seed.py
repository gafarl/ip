"""DEVELOPMENT-ONLY seed data.

Creates fictional employees, products, a price list, facilities, batches and opening
stock for local development with
GBO_AUTH_MODE=dev. These are NOT real GBO staff, products or prices. The script refuses to run unless GBO_ENV is
'development' or 'test'.

    GBO_ENV=development GBO_DATABASE_URL=... uv run python database/seed/dev_seed.py
"""

from __future__ import annotations

import os
import sys

import sqlalchemy as sa

DEV_EMPLOYEES = (
    # (employee_code, full_name, role_code, scope_type)
    ("DEV-ADMIN", "Dev Admin (fictional)", "super_admin", "company"),
    ("DEV-AUDITOR", "Dev Auditor (fictional)", "auditor", "company"),
    ("DEV-SALESMGR", "Dev Sales Manager (fictional)", "sales_manager", "company"),
    # A second manager, because nobody may approve their own discount.
    ("DEV-SALESMGR2", "Dev Sales Manager 2 (fictional)", "sales_manager", "company"),
    # A sales executive sees only the leads and accounts assigned to them.
    ("DEV-SALES", "Dev Sales Executive (fictional)", "sales_executive", "assigned_records"),
    # Operations (phase 4a): receive and move stock, plan dispatches, release batches and
    # approve adjustments (nobody approves their own adjustment).
    ("DEV-WAREHOUSE", "Dev Warehouse Operator (fictional)", "warehouse_operator", "company"),
    ("DEV-DISPATCH", "Dev Dispatch Coordinator (fictional)", "dispatch_logistics", "company"),
    ("DEV-PRODMGR", "Dev Production Manager (fictional)", "production_manager", "company"),
    # Manufacturing (phase 6a): approves BOMs and records QC tests; releases are by DEV-ADMIN.
    ("DEV-TECH", "Dev Technical Reviewer (fictional)", "technical_reviewer", "company"),
    # Agronomy (phase 6b): writes recommendations; DEV-TECH reviews them (never the author).
    ("DEV-AGRO", "Dev Agronomist (fictional)", "agronomist", "company"),
)

# Fictional catalogue so quotations can be tried locally. Not GBO products or prices;
# no GST rate is set (D7: finance enters real rates).
DEV_PRODUCTS = (
    # (sku, name, product_type/class, base unit, variants[(sku, name, size, uom, sales unit, price)])
    (
        "DEV-BIONPK",
        "Dev Bio-NPK liquid (fictional)",
        "biofertilizer",
        "litre",
        (
            ("DEV-BIONPK-1L", "1 litre", "1", "litre", "bottle", "100.00"),
            ("DEV-BIONPK-5L", "5 litre", "5", "litre", "can", "450.00"),
        ),
    ),
    (
        "DEV-SOILMIX",
        "Dev Soil conditioner (fictional)",
        "soil_conditioner",
        "kg",
        (("DEV-SOILMIX-25", "25 kg bag", "25", "kg", "bag", None),),
    ),
)
DEV_PRICE_LIST = "Dev general price list (fictional)"

# Fictional facilities, batches and opening stock (phase 4a). Not GBO sites or stock.
DEV_FACILITIES = (
    ("DEV-WH1", "Dev Test Warehouse One (fictional)", "warehouse"),
    ("DEV-WH2", "Dev Test Depot Two (fictional)", "warehouse"),
    ("DEV-PLANT", "Dev Test Plant (fictional)", "manufacturing"),
)
DEV_BATCHES = (
    # (product sku, batch number, quality status, made days ago, expires in days or None)
    ("DEV-BIONPK", "DEV-B-001", "released", 60, 300),
    ("DEV-BIONPK", "DEV-B-002", "pending", 5, 360),  # awaiting release: on hand, not available
    ("DEV-SOILMIX", "DEV-S-001", "released", 30, None),
)
DEV_OPENING_STOCK = (
    # (facility code, variant sku, batch number, quantity in the variant's sales unit)
    ("DEV-WH1", "DEV-BIONPK-1L", "DEV-B-001", "120"),
    ("DEV-WH1", "DEV-BIONPK-1L", "DEV-B-002", "60"),
    ("DEV-WH1", "DEV-BIONPK-5L", "DEV-B-001", "40"),
    ("DEV-WH1", "DEV-SOILMIX-25", "DEV-S-001", "80"),
    ("DEV-WH2", "DEV-BIONPK-1L", "DEV-B-001", "30"),
)


def seed_catalogue(conn: sa.Connection) -> None:
    price_list_id = conn.execute(
        sa.text("SELECT id FROM products.price_lists WHERE name = :n"), {"n": DEV_PRICE_LIST}
    ).scalar()
    if price_list_id is None:
        price_list_id = conn.execute(
            sa.text(
                "INSERT INTO products.price_lists (name, valid_from) "
                "VALUES (:n, DATE '2026-04-01') RETURNING id"
            ),
            {"n": DEV_PRICE_LIST},
        ).scalar_one()
    for sku, name, product_class, unit, variants in DEV_PRODUCTS:
        product_id = conn.execute(
            sa.text(
                "INSERT INTO products.products (sku, product_name, product_class, base_uom) "
                "VALUES (:sku, :name, :cls, :unit) "
                "ON CONFLICT (sku) DO UPDATE SET product_name = EXCLUDED.product_name "
                "RETURNING id"
            ),
            {"sku": sku, "name": name, "cls": product_class, "unit": unit},
        ).scalar_one()
        for v_sku, v_name, size, uom, sales_unit, price in variants:
            variant_id = conn.execute(
                sa.text(
                    "INSERT INTO products.product_variants "
                    "(product_id, sku, variant_name, pack_size, pack_uom, sales_unit) "
                    "VALUES (:p, :sku, :name, :size, :uom, :su) "
                    "ON CONFLICT (sku) DO UPDATE SET variant_name = EXCLUDED.variant_name "
                    "RETURNING id"
                ),
                {
                    "p": product_id,
                    "sku": v_sku,
                    "name": v_name,
                    "size": size,
                    "uom": uom,
                    "su": sales_unit,
                },
            ).scalar_one()
            if price is not None:
                conn.execute(
                    sa.text(
                        "INSERT INTO products.price_list_items "
                        "(price_list_id, product_variant_id, unit_price) VALUES (:pl, :v, :price) "
                        "ON CONFLICT (price_list_id, product_variant_id) DO NOTHING"
                    ),
                    {"pl": price_list_id, "v": variant_id, "price": price},
                )
        print(f"seeded product {sku}")


def seed_inventory(conn: sa.Connection) -> None:
    for code, name, kind in DEV_FACILITIES:
        conn.execute(
            sa.text(
                "INSERT INTO inventory.facilities (facility_code, facility_name, facility_type) "
                "VALUES (:c, :n, :t) ON CONFLICT (facility_code) DO NOTHING"
            ),
            {"c": code, "n": name, "t": kind},
        )
    for sku, number, status, made_ago, expires_in in DEV_BATCHES:
        conn.execute(
            sa.text(
                "INSERT INTO inventory.batches (product_id, batch_number, quality_status, "
                "manufactured_on, expiry_date, quality_decided_at) "
                "SELECT p.id, :b, :s, CURRENT_DATE - CAST(:made AS integer), CURRENT_DATE + CAST(:exp AS integer), "
                "CASE WHEN CAST(:s AS text) = 'pending' THEN NULL ELSE now() END "
                "FROM products.products p WHERE p.sku = :sku "
                "ON CONFLICT (product_id, batch_number) DO NOTHING"
            ),
            {"sku": sku, "b": number, "s": status, "made": made_ago, "exp": expires_in},
        )
    for facility, v_sku, number, quantity in DEV_OPENING_STOCK:
        # Opening stock is posted once per facility, variant and batch; re-running adds nothing.
        conn.execute(
            sa.text(
                "INSERT INTO inventory.stock_movements (facility_id, product_id, product_variant_id, "
                "batch_id, movement_type, direction, quantity, unit, reference_type, notes) "
                "SELECT f.id, v.product_id, v.id, b.id, 'receipt', 'in', :q, v.sales_unit, 'receipt', "
                "'Opening stock (dev seed, fictional)' "
                "FROM inventory.facilities f, products.product_variants v, inventory.batches b "
                "WHERE f.facility_code = :f AND v.sku = :v AND b.product_id = v.product_id "
                "AND b.batch_number = :b AND NOT EXISTS (SELECT 1 FROM inventory.stock_movements m "
                "WHERE m.facility_id = f.id AND m.product_variant_id = v.id AND m.batch_id = b.id)"
            ),
            {"f": facility, "v": v_sku, "b": number, "q": quantity},
        )
    print("seeded facilities, batches and opening stock")


def main() -> int:
    env = os.environ.get("GBO_ENV", "production")
    if env not in ("development", "test"):
        print(f"Refusing to seed development data when GBO_ENV={env!r}.", file=sys.stderr)
        return 1
    url = os.environ.get("GBO_DATABASE_URL")
    if not url:
        print("Set GBO_DATABASE_URL.", file=sys.stderr)
        return 1

    engine = sa.create_engine(url)
    with engine.begin() as conn:
        for code, name, role, scope in DEV_EMPLOYEES:
            employee_id = conn.execute(
                sa.text(
                    "INSERT INTO core.employees (employee_code, full_name) VALUES (:code, :name) "
                    "ON CONFLICT (employee_code) DO UPDATE SET full_name = EXCLUDED.full_name "
                    "RETURNING id"
                ),
                {"code": code, "name": name},
            ).scalar_one()
            conn.execute(
                sa.text(
                    "INSERT INTO security.employee_roles (employee_id, role_id, scope_type) "
                    "SELECT :eid, r.id, :scope FROM security.roles r WHERE r.code = :role "
                    "ON CONFLICT DO NOTHING"
                ),
                {"eid": employee_id, "role": role, "scope": scope},
            )
            print(f"seeded {code} ({role}, {scope})")
        seed_catalogue(conn)
        seed_inventory(conn)
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
