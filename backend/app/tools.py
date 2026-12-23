"""Typed, allow-listed read tools over synthetic demo data."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .schemas import PRIORITY_LABELS, STATUS_LABELS, Slots


class ToolInputError(ValueError):
    pass


def _clean(value: str, field: str) -> str:
    if not isinstance(value, str):
        raise ToolInputError(f"{field} 必须是字符串")
    cleaned = value.strip().upper()
    if not cleaned or len(cleaned) > 64:
        raise ToolInputError(f"{field} 长度不合法")
    return cleaned


class ToolService:
    """The only code allowed to read demo business data for the model."""

    READ_TOOLS = frozenset({"lookup_device", "get_work_order"})

    def __init__(self, *, today_provider: Any = date.today):
        self.today_provider = today_provider

    def lookup_device(self, session: Session, serial_no: str) -> dict[str, Any]:
        serial = _clean(serial_no, "serial_no")
        row = session.execute(
            select(models.Device, models.Store)
            .join(models.Store, models.Device.store_id == models.Store.id)
            .where(models.Device.serial_no == serial)
        ).first()
        if row is None:
            return {
                "ok": False,
                "error": {
                    "code": "NOT_FOUND",
                    "message": f"演示业务库中未找到序列号 {serial} 对应的设备",
                },
            }
        device, store = row
        today = self.today_provider()
        days = (device.warranty_end - today).days
        if days >= 0:
            warranty_status = "in_warranty"
            warranty_label = "在保"
        else:
            warranty_status = "out_of_warranty"
            warranty_label = "已过保"
        data = {
            "serial_no": device.serial_no,
            "model": device.model,
            "firmware_version": device.firmware_version,
            "device_status": device.status,
            "store_code": store.code,
            "store_name": store.name,
            "purchase_date": device.purchase_date.isoformat(),
            "warranty_end": device.warranty_end.isoformat(),
            "warranty_status": warranty_status,
            "warranty_label": warranty_label,
            "warranty_days_remaining": max(0, days),
        }
        return {"ok": True, "data": data}

    def get_work_order(self, session: Session, work_order_no: str) -> dict[str, Any]:
        number = _clean(work_order_no, "work_order_no")
        row = session.execute(
            select(models.WorkOrder, models.Store)
            .join(models.Store, models.WorkOrder.store_id == models.Store.id)
            .where(models.WorkOrder.work_order_no == number)
        ).first()
        if row is None:
            return {
                "ok": False,
                "error": {
                    "code": "NOT_FOUND",
                    "message": f"演示业务库中未找到工单 {number}",
                },
            }
        order, store = row
        data = {
            "work_order_no": order.work_order_no,
            "status": order.status,
            "status_label": STATUS_LABELS.get(order.status, order.status),
            "priority": order.priority,
            "priority_label": PRIORITY_LABELS.get(order.priority, order.priority),
            "device_serial": order.device_serial,
            "store_code": store.code,
            "store_name": store.name,
            "title": order.title,
            "issue_summary": order.issue_summary,
            "updated_at": order.updated_at.isoformat(timespec="minutes"),
        }
        return {"ok": True, "data": data}

    def execute_read_tool(
        self, session: Session, name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        if name not in self.READ_TOOLS:
            return {
                "ok": False,
                "error": {"code": "TOOL_NOT_ALLOWED", "message": "该工具不在只读白名单中"},
            }
        try:
            if name == "lookup_device":
                if set(arguments.keys()) != {"serial_no"}:
                    raise ToolInputError("lookup_device 仅接受 serial_no 参数")
                return self.lookup_device(session, str(arguments["serial_no"]))
            if set(arguments.keys()) != {"work_order_no"}:
                raise ToolInputError("get_work_order 仅接受 work_order_no 参数")
            return self.get_work_order(session, str(arguments["work_order_no"]))
        except ToolInputError as exc:
            return {"ok": False, "error": {"code": "VALIDATION_ERROR", "message": str(exc)}}
        except Exception:
            return {
                "ok": False,
                "error": {"code": "UPSTREAM_ERROR", "message": "演示业务库暂时无法完成查询"},
            }

    @staticmethod
    def format_device_fact(data: dict[str, Any]) -> str:
        return (
            f"设备 {data['serial_no']}：型号 {data['model']}，位于{data['store_name']}"
            f"（{data['store_code']}）；购买日期 {data['purchase_date']}，"
            f"保修截止 {data['warranty_end']}，当前{warranty_short(data)}；"
            f"固件版本 {data['firmware_version']}，设备状态 {device_status_label(data['device_status'])}。"
        )

    @staticmethod
    def format_work_order_fact(data: dict[str, Any]) -> str:
        return (
            f"工单 {data['work_order_no']}（{data['title']}）当前状态：{data['status_label']}"
            f"（{data['status']}）；优先级：{data['priority_label']}（{data['priority']}）；"
            f"关联设备 {data['device_serial']}，门店 {data['store_name']}，"
            f"最近更新 {data['updated_at'].replace('T', ' ')}。"
        )


def warranty_short(data: dict[str, Any]) -> str:
    if data.get("warranty_status") == "in_warranty":
        return f"在保（剩余 {data.get('warranty_days_remaining', 0)} 天）"
    return "已过保"


def device_status_label(status: str) -> str:
    return {"active": "在用", "inactive": "停用", "retired": "已退役"}.get(status, status)


def derive_tool_calls(slots: Slots) -> list[dict[str, str]]:
    """Deterministic tool planner: only known, necessary read-only calls."""

    calls: list[dict[str, str]] = []
    if slots.serial_no:
        calls.append({"name": "lookup_device", "arguments": {"serial_no": slots.serial_no}})
    if slots.work_order_no:
        calls.append({"name": "get_work_order", "arguments": {"work_order_no": slots.work_order_no}})
    return calls[:4]
