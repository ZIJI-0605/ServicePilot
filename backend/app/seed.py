"""Seed synthetic demo users, stores, devices and work orders."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models
from .security import hash_password


def seed_demo_data(session: Session, root_dir: Path) -> dict[str, int]:
    path = root_dir / "data" / "seed" / "demo_data.json"
    data = json.loads(path.read_text(encoding="utf-8"))

    user_count = session.scalar(select(func.count()).select_from(models.User)) or 0
    if user_count == 0:
        for user in data["users"]:
            session.add(
                models.User(
                    username=user["username"],
                    display_name=user["display_name"],
                    role=user["role"],
                    password_hash=hash_password(data["demo_password"]),
                )
            )
        session.flush()

    store_rows = {}
    if (session.scalar(select(func.count()).select_from(models.Store)) or 0) == 0:
        for store in data["stores"]:
            row = models.Store(code=store["code"], name=store["name"], city=store["city"])
            session.add(row)
            session.flush()
            store_rows[store["code"]] = row
    else:
        store_rows = {s.code: s for s in session.scalars(select(models.Store)).all()}

    if (session.scalar(select(func.count()).select_from(models.Device)) or 0) == 0:
        for device in data["devices"]:
            session.add(
                models.Device(
                    serial_no=device["serial_no"],
                    model=device["model"],
                    firmware_version=device["firmware_version"],
                    store_id=store_rows[device["store_code"]].id,
                    purchase_date=date.fromisoformat(device["purchase_date"]),
                    warranty_end=date.fromisoformat(device["warranty_end"]),
                    status=device.get("status", "active"),
                )
            )

    if (session.scalar(select(func.count()).select_from(models.WorkOrder)) or 0) == 0:
        for order in data["work_orders"]:
            session.add(
                models.WorkOrder(
                    work_order_no=order["work_order_no"],
                    store_id=store_rows[order["store_code"]].id,
                    device_serial=order["device_serial"],
                    title=order["title"],
                    issue_summary=order["issue_summary"],
                    priority=order["priority"],
                    status=order["status"],
                    source=order.get("source", "seed_demo"),
                    idempotency_key=order.get("idempotency_key"),
                    created_by=None,
                    created_at=datetime.fromisoformat(order["created_at"]),
                    updated_at=datetime.fromisoformat(order["updated_at"]),
                )
            )
    session.commit()
    return {
        "users": session.scalar(select(func.count()).select_from(models.User)) or 0,
        "stores": session.scalar(select(func.count()).select_from(models.Store)) or 0,
        "devices": session.scalar(select(func.count()).select_from(models.Device)) or 0,
        "work_orders": session.scalar(select(func.count()).select_from(models.WorkOrder)) or 0,
    }
