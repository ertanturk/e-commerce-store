"""Generate a large, Turkish-language dataset for a non-production database.

Run a read-only preflight with::

    uv run python -m src.database.seed_gen

Writes require both ``--execute`` and an exact ``--confirm-database`` value.
The script never deletes existing data and relies on the database's normal
triggers; it does not insert Audit.AuditLog rows directly. It commits in stages
and order batches, so a failed run can leave partial data; keep its printed run
ID for manual cleanup. Synthetic order history does not change catalog stock.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from sqlalchemy import insert, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.settings import get_website_settings
from src.database.models.main.main_model import (
    Address,
    Cart,
    CartItem,
    Coupon,
    Order,
    OrderItem,
    Payment,
    Person,
    PhoneNumber,
    Product,
    ProductVariant,
    Shipment,
    ShipmentItem,
    Verification,
    Wishlist,
)
from src.database.repositories.connection import MainSessionLocal, main_engine
from src.utils.security.argon import Argon2PasswordHasher
from src.utils.security.otp import OTP

DEFAULT_PEOPLE = 10_000
DEFAULT_ORDERS = 500_000
DEFAULT_COUPONS = 10
DEFAULT_CART_ITEMS = 2_000
DEFAULT_BATCH_SIZE = 500
MONEY_QUANTUM = Decimal("0.01")

FIRST_NAMES = (
    "Ada",
    "Ahmet",
    "Aylin",
    "Barış",
    "Beren",
    "Bora",
    "Cem",
    "Deniz",
    "Defne",
    "Ece",
    "Elif",
    "Emre",
    "Esra",
    "Eylül",
    "Gökhan",
    "İpek",
    "Kerem",
    "Leyla",
    "Mert",
    "Mina",
    "Oğuz",
    "Öykü",
    "Selin",
    "Zeynep",
)

MIDDLE_NAMES = ("", "", "Can", "Deniz", "Ece", "Mert", "Nur", "Su")

LAST_NAMES = (
    "Acar",
    "Aksoy",
    "Arslan",
    "Aydın",
    "Çelik",
    "Demir",
    "Doğan",
    "Erdoğan",
    "Güneş",
    "Kaya",
    "Koç",
    "Öztürk",
    "Şahin",
    "Yıldırım",
    "Yılmaz",
)

TURKISH_ADDRESSES = (
    ("İstanbul", "Kadıköy", "Caferağa", "Moda Caddesi"),
    ("Ankara", "Çankaya", "Ayrancı", "Hoşdere Caddesi"),
    ("İzmir", "Konak", "Alsancak", "Kıbrıs Şehitleri Caddesi"),
    ("Bursa", "Nilüfer", "İhsaniye", "Fatih Sultan Mehmet Bulvarı"),
    ("Antalya", "Muratpaşa", "Lara", "Fener Caddesi"),
    ("Eskişehir", "Tepebaşı", "Hoşnudiye", "İsmet İnönü Caddesi"),
    ("Konya", "Selçuklu", "Yazır", "Yeni İstanbul Caddesi"),
    ("Samsun", "Atakum", "Mimarsinan", "Atatürk Bulvarı"),
)

CARRIER_NAMES = ("Yurtiçi Kargo", "Aras Kargo", "MNG Kargo", "PTT Kargo")
COUPON_NAMES = (
    ("Hoş Geldin", "İlk alışverişe özel test kuponu."),
    ("Bahar İndirimi", "Bahar koleksiyonu için test kuponu."),
    ("Evini Güzelleştir", "Ev ve yaşam ürünlerinde test kuponu."),
    ("El Emeği", "El yapımı ürünlerde test kuponu."),
    ("Mutlu Alışveriş", "Test ortamı için indirim kuponu."),
    ("Güzel Günler", "Seçili ürünlerde test kuponu."),
    ("Yeni Sezon", "Yeni sezon ürünlerinde test kuponu."),
    ("Küçük Mutluluklar", "Dekorasyon ürünlerinde test kuponu."),
    ("Sana Özel", "Test hesabına özel indirim kuponu."),
    ("Teşekkürler", "Müşteri deneyimi testi için kupon."),
)


@dataclass(frozen=True)
class VariantSeed:
    variant_id: int
    product_name: str
    sku: str
    color: str | None
    size: str | None
    base_price: Decimal
    discount_price: Decimal | None
    kdv_rate: Decimal


@dataclass(frozen=True)
class PersonSeed:
    username: str
    first_name: str
    middle_name: str | None
    last_name: str
    email: str
    phone_number: str
    province: str
    district: str
    neighborhood: str
    street: str
    building_no: str
    apartment_no: str
    zip_code: str

    @property
    def recipient_name(self) -> str:
        return " ".join(
            part for part in (self.first_name, self.middle_name, self.last_name) if part
        )

    def address_values(self, person_id: int) -> dict[str, object]:
        return {
            "person_id": person_id,
            "title": "Ev",
            "recipient_name": self.recipient_name,
            "recipient_phone": f"+90{self.phone_number}",
            "country": "Türkiye",
            "province": self.province,
            "district": self.district,
            "neighborhood": self.neighborhood,
            "street": self.street,
            "building_no": self.building_no,
            "apartment_no": self.apartment_no,
            "zip_code": self.zip_code,
            "is_default": True,
        }

    def address_snapshot(self) -> str:
        address = self.address_values(person_id=0)
        address.pop("person_id")
        return json.dumps(address, ensure_ascii=False)


def chunks[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for offset in range(0, len(items), size):
        yield items[offset : offset + size]


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _random_people(
    count: int,
    run_id: str,
    rng: random.Random,
    phone_start: int,
) -> list[PersonSeed]:
    people: list[PersonSeed] = []
    for index in range(count):
        first_name = rng.choice(FIRST_NAMES)
        middle_name = rng.choice(MIDDLE_NAMES) or None
        last_name = rng.choice(LAST_NAMES)
        province, district, neighborhood, street = rng.choice(TURKISH_ADDRESSES)
        phone_number = f"5{phone_start + index:09d}"
        people.append(
            PersonSeed(
                username=f"sg{run_id[:8]}{index:010d}",
                first_name=first_name,
                middle_name=middle_name,
                last_name=last_name,
                email=f"seed-{run_id}-{index:05d}@example.invalid",
                phone_number=phone_number,
                province=province,
                district=district,
                neighborhood=neighborhood,
                street=street,
                building_no=str(rng.randint(1, 180)),
                apartment_no=str(rng.randint(1, 30)),
                zip_code=f"{rng.randint(10000, 81999)}",
            )
        )
    return people


def _phone_start(count: int, rng: random.Random) -> int:
    return rng.randint(100_000_000, 999_999_999 - count)


async def _phone_numbers_available(
    session: AsyncSession, people: Sequence[PersonSeed], batch_size: int
) -> bool:
    numbers = [person.phone_number for person in people]
    for number_batch in chunks(numbers, batch_size):
        existing = await session.scalar(
            select(PhoneNumber.phone_number)
            .where(PhoneNumber.phone_number.in_(number_batch))
            .limit(1)
        )
        if existing is not None:
            return False
    return True


async def _load_variants(session: AsyncSession) -> list[VariantSeed]:
    rows = await session.execute(
        select(
            ProductVariant.variant_id,
            Product.name,
            ProductVariant.sku,
            ProductVariant.color,
            ProductVariant.size,
            ProductVariant.base_price,
            ProductVariant.discount_price,
            ProductVariant.kdv_rate,
        )
        .join(Product, Product.product_id == ProductVariant.product_id)
        .where(ProductVariant.is_active == true(), Product.is_active == true())
        .order_by(ProductVariant.variant_id)
    )
    return [
        VariantSeed(
            variant_id=row.variant_id,
            product_name=row.name,
            sku=row.sku,
            color=row.color,
            size=row.size,
            base_price=Decimal(row.base_price),
            discount_price=(
                Decimal(row.discount_price) if row.discount_price is not None else None
            ),
            kdv_rate=Decimal(row.kdv_rate),
        )
        for row in rows
    ]


async def _insert_people(
    people: Sequence[PersonSeed],
    run_id: str,
    batch_size: int,
    password_hash: str,
    otp: OTP,
) -> dict[str, int]:
    """Bulk-create the records created by the registration repository."""
    now = datetime.now(UTC).replace(tzinfo=None)
    expires_at = now + timedelta(minutes=10)
    person_ids: dict[str, int] = {}

    async with MainSessionLocal() as session, session.begin():
        for people_batch in chunks(people, batch_size):
            person_rows = [
                {
                    "username": person.username,
                    "password_hash": password_hash,
                    "first_name": person.first_name,
                    "middle_name": person.middle_name,
                    "last_name": person.last_name,
                    "email": person.email,
                    "status": "Active",
                }
                for person in people_batch
            ]
            await session.execute(insert(Person), person_rows)

        usernames = [person.username for person in people]
        for username_batch in chunks(usernames, batch_size):
            rows = await session.execute(
                select(Person.person_id, Person.username).where(
                    Person.username.in_(username_batch)
                )
            )
            person_ids.update({row.username: row.person_id for row in rows})

        if len(person_ids) != len(people):
            raise RuntimeError("Could not resolve all generated person IDs.")

        phone_rows: list[dict[str, object]] = []
        verification_rows: list[dict[str, object]] = []
        cart_rows: list[dict[str, object]] = []
        wishlist_rows: list[dict[str, object]] = []
        address_rows: list[dict[str, object]] = []
        for person in people:
            person_id = person_ids[person.username]
            phone_rows.append(
                {
                    "person_id": person_id,
                    "calling_code": "90",
                    "phone_number": person.phone_number,
                    "is_primary": True,
                }
            )
            for verification_type, target in (
                ("Email", person.email),
                ("Phone", f"+90{person.phone_number}"),
            ):
                verification_rows.append(
                    {
                        "person_id": person_id,
                        "type": verification_type,
                        "target_value": target,
                        "code_hash": otp.hash_otp(otp.generate_otp()),
                        "expires_at": expires_at,
                        "verified_at": now,
                    }
                )
            cart_rows.append({"person_id": person_id})
            wishlist_rows.append({"person_id": person_id})
            address_rows.append(person.address_values(person_id))

        for model, rows in (
            (PhoneNumber, phone_rows),
            (Verification, verification_rows),
            (Cart, cart_rows),
            (Wishlist, wishlist_rows),
            (Address, address_rows),
        ):
            for row_batch in chunks(rows, batch_size):
                await session.execute(insert(model), list(row_batch))

    print(
        f"Created {len(people):,} people, {len(people) * 2:,} verified contact records, "
        f"and {len(people):,} each of phones, carts, wishlists, and addresses "
        f"(run {run_id}).",
        flush=True,
    )
    return person_ids


async def _insert_cart_items(
    people: Sequence[PersonSeed],
    person_ids: dict[str, int],
    variants: Sequence[VariantSeed],
    count: int,
    batch_size: int,
    rng: random.Random,
) -> None:
    if count == 0:
        return
    selected_people = people[:count]
    selected_ids = [person_ids[person.username] for person in selected_people]
    cart_ids: dict[int, int] = {}
    async with MainSessionLocal() as session, session.begin():
        for id_batch in chunks(selected_ids, batch_size):
            rows = await session.execute(
                select(Cart.cart_id, Cart.person_id).where(Cart.person_id.in_(id_batch))
            )
            cart_ids.update({row.person_id: row.cart_id for row in rows})

        if len(cart_ids) != count:
            raise RuntimeError("Could not resolve generated cart IDs.")

        cart_item_rows = [
            {
                "cart_id": cart_ids[person_ids[person.username]],
                "variant_id": rng.choice(variants).variant_id,
                "quantity": rng.randint(1, 3),
            }
            for person in selected_people
        ]
        for row_batch in chunks(cart_item_rows, batch_size):
            await session.execute(insert(CartItem), list(row_batch))
    print(f"Added {count:,} cart items.", flush=True)


async def _insert_coupons(count: int, run_id: str, batch_size: int) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    valid_from = now - timedelta(days=30)
    valid_until = now + timedelta(days=365)
    coupon_rows: list[dict[str, object]] = []
    for index in range(count):
        name, description = COUPON_NAMES[index % len(COUPON_NAMES)]
        coupon_rows.append(
            {
                "code": f"TEST-{run_id.upper()}-{index + 1:02d}",
                "name": name,
                "description": description,
                "discount_type": "Percentage",
                "discount_value": Decimal("10.00"),
                "max_discount": Decimal("500.00"),
                "min_order_amount": Decimal("0.00"),
                "usage_limit_total": 1_000,
                "usage_limit_per_person": 1,
                "valid_from": valid_from,
                "valid_until": valid_until,
                "is_active": True,
            }
        )
    async with MainSessionLocal() as session, session.begin():
        for row_batch in chunks(coupon_rows, batch_size):
            await session.execute(insert(Coupon), list(row_batch))
    print(f"Created {count:,} Turkish-language coupons.", flush=True)


async def _insert_orders(
    *,
    order_count: int,
    run_id: str,
    people: Sequence[PersonSeed],
    person_ids: dict[str, int],
    variants: Sequence[VariantSeed],
    batch_size: int,
    rng: random.Random,
) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    async with MainSessionLocal() as session:
        for first_index in range(0, order_count, batch_size):
            last_index = min(first_index + batch_size, order_count)
            order_data: list[dict[str, object]] = []
            line_data: list[tuple[str, VariantSeed, int, Decimal, Decimal]] = []
            for index in range(first_index, last_index):
                person = people[rng.randrange(len(people))]
                person_id = person_ids[person.username]
                variant = rng.choice(variants)
                quantity = rng.randint(1, 3)
                base_price = _money(variant.base_price)
                unit_price = _money(variant.discount_price or variant.base_price)
                line_total = _money(unit_price * quantity)
                subtotal = _money(base_price * quantity)
                total_discount = _money(subtotal - line_total)
                tax_rate = variant.kdv_rate / Decimal(100)
                total_kdv = _money(line_total - line_total / (Decimal(1) + tax_rate))
                order_number = f"TEST-{run_id.upper()}-{index + 1:07d}"
                address_snapshot = person.address_snapshot()
                order_data.append(
                    {
                        "person_id": person_id,
                        "order_number": order_number,
                        "status": "Delivered",
                        "subtotal": subtotal,
                        "total_discount": total_discount,
                        "total_kdv": total_kdv,
                        "shipping_cost": Decimal("0.00"),
                        "total_price": line_total,
                        "shipping_address_snapshot": address_snapshot,
                        "billing_snapshot": address_snapshot,
                        "billing_tc_no": None,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                line_data.append(
                    (
                        order_number,
                        variant,
                        quantity,
                        base_price,
                        unit_price,
                    )
                )

            order_numbers = [str(row["order_number"]) for row in order_data]
            async with session.begin():
                await session.execute(insert(Order), order_data)
                order_id_rows = await session.execute(
                    select(Order.order_id, Order.order_number).where(
                        Order.order_number.in_(order_numbers)
                    )
                )
                order_ids = {row.order_number: row.order_id for row in order_id_rows}
                if len(order_ids) != len(order_data):
                    raise RuntimeError("Could not resolve generated order IDs.")

                order_item_rows: list[dict[str, object]] = []
                payments: list[dict[str, object]] = []
                shipments: list[dict[str, object]] = []
                for line in line_data:
                    order_number, variant, quantity, base_price, unit_price = line
                    order_id = order_ids[order_number]
                    line_total = _money(unit_price * quantity)
                    total_kdv = _money(
                        line_total
                        - line_total / (Decimal(1) + variant.kdv_rate / Decimal(100))
                    )
                    order_item_rows.append(
                        {
                            "order_id": order_id,
                            "variant_id": variant.variant_id,
                            "product_name_snapshot": variant.product_name,
                            "sku_snapshot": variant.sku,
                            "color_snapshot": variant.color,
                            "size_snapshot": variant.size,
                            "quantity": quantity,
                            "base_unit_price": base_price,
                            "unit_price": unit_price,
                            "coupon_discount": Decimal("0.00"),
                            "kdv_rate": variant.kdv_rate,
                            "total_kdv": total_kdv,
                            "total_price": line_total,
                            "created_at": now,
                        }
                    )
                    method = rng.choice(("Credit Card", "Debit Card", "Bank Transfer"))
                    installment_count = (
                        rng.randint(1, 3) if method == "Credit Card" else 1
                    )
                    for payment_status, suffix in (("Failed", "F"), ("Succeeded", "S")):
                        payments.append(
                            {
                                "order_id": order_id,
                                "parent_payment_id": None,
                                "provider_txn_id": (
                                    f"TEST-{run_id}-{order_number.rsplit('-', 1)[-1]}-{suffix}"
                                ),
                                "type": "Charge",
                                "method": method,
                                "status": payment_status,
                                "amount": line_total,
                                "installment_count": installment_count,
                                "failure_reason": (
                                    "Test ödeme reddi"
                                    if payment_status == "Failed"
                                    else None
                                ),
                                "paid_at": now
                                if payment_status == "Succeeded"
                                else None,
                                "created_at": now,
                            }
                        )
                    shipments.append(
                        {
                            "order_id": order_id,
                            "type": "Outbound",
                            "carrier": rng.choice(CARRIER_NAMES),
                            "tracking_number": None,
                            "tracking_url": None,
                            "status": "Delivered",
                            "shipped_at": now,
                            "delivered_at": now,
                            "created_at": now,
                            "updated_at": now,
                        }
                    )

                await session.execute(insert(OrderItem), order_item_rows)
                await session.execute(insert(Payment), payments)
                await session.execute(insert(Shipment), shipments)

                item_rows = await session.execute(
                    select(OrderItem.order_id, OrderItem.order_item_id).where(
                        OrderItem.order_id.in_(list(order_ids.values()))
                    )
                )
                item_ids = {row.order_id: row.order_item_id for row in item_rows}
                shipment_rows = await session.execute(
                    select(Shipment.order_id, Shipment.shipment_id).where(
                        Shipment.order_id.in_(list(order_ids.values())),
                        Shipment.type == "Outbound",
                    )
                )
                shipment_ids = {row.order_id: row.shipment_id for row in shipment_rows}
                if len(item_ids) != len(order_data) or len(shipment_ids) != len(
                    order_data
                ):
                    raise RuntimeError(
                        "Could not resolve generated item or shipment IDs."
                    )

                shipment_item_rows = [
                    {
                        "shipment_id": shipment_ids[order_ids[order_number]],
                        "order_item_id": item_ids[order_ids[order_number]],
                        "quantity": quantity,
                    }
                    for order_number, _, quantity, _, _ in line_data
                ]
                await session.execute(insert(ShipmentItem), shipment_item_rows)

            print(
                f"Created orders {first_index + 1:,}-{last_index:,} "
                "with items, payments, and outbound shipments.",
                flush=True,
            )


async def _preflight() -> tuple[str, list[VariantSeed]]:
    async with MainSessionLocal() as session:
        database_name = str(await session.scalar(text("SELECT DB_NAME()")))
        variants = await _load_variants(session)
    if not variants:
        raise RuntimeError(
            "No active product variants found. Seed the catalog before generating orders."
        )
    return database_name, variants


async def _run(args: argparse.Namespace) -> None:
    environment = get_website_settings().APP_ENV.strip().casefold()
    if environment in {"prod", "production"}:
        raise RuntimeError("Synthetic database seeding is blocked in production.")
    if args.people < 1 or args.orders < 1 or args.coupons < 0 or args.cart_items < 0:
        raise ValueError(
            "Counts must be positive (cart items and coupons may be zero)."
        )
    if args.cart_items > args.people:
        raise ValueError("Cart item count cannot exceed the number of generated carts.")
    if args.batch_size < 1:
        raise ValueError("Batch size must be at least 1.")

    database_name, variants = await _preflight()
    print(f"Database: {database_name}")
    print(f"Active catalog variants available: {len(variants):,}")
    print(
        "Planned records: "
        f"{args.people:,} people, {args.people * 2:,} verifications, "
        f"{args.people:,} phones/carts/wishlists/addresses, "
        f"{args.orders:,} orders/items/shipments/shipment-items, "
        f"{args.orders * 2:,} payments, {args.coupons:,} coupons, "
        f"{args.cart_items:,} cart items."
    )
    print("No Audit.AuditLog records will be inserted directly.")
    print("Synthetic orders leave catalog stock unchanged.")
    print(
        "Audit triggers remain enabled; if active, they will record seeded "
        f"orders, payments, and coupons (up to {args.orders * 3 + args.coupons:,} rows)."
    )

    if not args.execute:
        print("Read-only preflight complete. Pass --execute to write records.")
        return
    if args.confirm_database != database_name:
        raise RuntimeError(
            "Write confirmation mismatch. Pass --confirm-database with the exact "
            "database name printed above."
        )

    seed_password = os.environ.get("SEED_PASSWORD")
    if not seed_password:
        raise RuntimeError(
            "Set SEED_PASSWORD to a test-only password shared by generated accounts."
        )

    run_id = uuid4().hex[:10]
    # Seed randomness affects only synthetic values; OTPs use the secure OTP provider.
    rng = random.Random(args.seed)  # nosec B311
    async with MainSessionLocal() as session:
        phone_start = _phone_start(args.people, rng)
        for _ in range(100):
            people = _random_people(args.people, run_id, rng, phone_start)
            if await _phone_numbers_available(session, people, args.batch_size):
                break
            phone_start = _phone_start(args.people, rng)
        else:
            raise RuntimeError("Could not find an unused synthetic phone range.")

    print(f"Seed run ID: {run_id}", flush=True)
    password_hash = Argon2PasswordHasher().hash_password(seed_password)
    otp = OTP()
    person_ids = await _insert_people(
        people,
        run_id,
        args.batch_size,
        password_hash,
        otp,
    )
    await _insert_cart_items(
        people,
        person_ids,
        variants,
        args.cart_items,
        args.batch_size,
        rng,
    )
    await _insert_coupons(args.coupons, run_id, args.batch_size)
    await _insert_orders(
        order_count=args.orders,
        run_id=run_id,
        people=people,
        person_ids=person_ids,
        variants=variants,
        batch_size=args.batch_size,
        rng=rng,
    )
    print(f"Seed run {run_id} completed.", flush=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--people", type=int, default=DEFAULT_PEOPLE)
    parser.add_argument("--orders", type=int, default=DEFAULT_ORDERS)
    parser.add_argument("--coupons", type=int, default=DEFAULT_COUPONS)
    parser.add_argument("--cart-items", type=int, default=DEFAULT_CART_ITEMS)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--seed", type=int, default=None, help="Random-data seed")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Insert data; otherwise only run the read-only preflight.",
    )
    parser.add_argument(
        "--confirm-database",
        help="Exact database name confirmation required with --execute.",
    )
    return parser


async def _main(args: argparse.Namespace) -> None:
    try:
        await _run(args)
    finally:
        await main_engine.dispose()


def main() -> None:
    asyncio.run(_main(_parser().parse_args()))


if __name__ == "__main__":
    main()
