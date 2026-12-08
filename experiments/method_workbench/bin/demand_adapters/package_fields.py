"""Business columns edited in Base and projections of recorded worker facts."""

from __future__ import annotations

import json
import re

from .base import DemandConfigError
def _unwrap_cell(value):
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("link") or ""))
            else:
                parts.append(str(item))
        return "".join(parts)
    if isinstance(value, dict):
        return value.get("text") or value.get("link") or value
    return value


PACKAGE_INPUT = {
    "state": "分配状态",
    "person": "主审",
    "decided_by": "指派人",
    "brief_ref": "原委派链接",
    "purpose": "用途",
    "required_scope": "范围项",
    "work_bundle": "工作包分组",
    "allow_bundle_expansion": "允许组内接入",
}
COORDINATION_INPUT = {
    "package_id": "中央调度包号",
    "decided_by": "调度人",
    "assignment_revision": "分配版次",
    "target_uuid": "共享对象UUID",
    "writer_package_id": "写者包号",
    "write_state": "写入状态",
}
SELECT = {"工作状态", "对象类型", "状态", "工作包分组", "成员来源", "批复结论", "分配状态", "写入状态"}
LINKS = {"交付链接", "阶段交付链接", "依据链接", "原委派链接", "计划文档链接", "补充说明链接"}


def one_value(fields, name):
    raw = fields.get(name)
    if isinstance(raw, list) and raw:
        if all(isinstance(item, dict) and "text" in item and not item.get("link") for item in raw):
            return _unwrap_cell(raw)
        if len(raw) != 1:
            raise DemandConfigError(f"{name} must contain one value")
        return raw[0]
    return None if raw == [] else raw


def text_cell(fields, name):
    value = one_value(fields, name)
    if isinstance(value, dict):
        value = value.get("text") or value.get("name")
    return value.strip() if isinstance(value, str) else None


def person_cell(fields, name):
    value = one_value(fields, name)
    if isinstance(value, dict):
        value = value.get("id") or value.get("open_id") or value.get("user_id")
    return value.strip() if isinstance(value, str) else None


def link_cell(fields, name):
    value = one_value(fields, name)
    if isinstance(value, dict):
        value = value.get("link") or value.get("url")
    if isinstance(value, str):
        match = re.fullmatch(r"\[[^\]]*\]\((https://[^\s]+)\)", value)
        return match[1] if match else value.strip()
    return None


def number_cell(fields, name):
    value = one_value(fields, name)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise DemandConfigError(f"{name} must contain a positive integer")
    try:
        converted = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise DemandConfigError(f"{name} must contain a positive integer") from exc
    if converted < 1 or (isinstance(value, float) and value != converted):
        raise DemandConfigError(f"{name} must contain a positive integer")
    return converted


def assignment_input(fields):
    result = {key: text_cell(fields, column) for key, column in PACKAGE_INPUT.items()
              if key not in ("person", "decided_by", "brief_ref", "allow_bundle_expansion", "required_scope")}
    if result["state"] == "open" and (acceptance := text_cell(fields, "验收标准")):
        result["acceptance"] = acceptance
    result["person"] = person_cell(fields, PACKAGE_INPUT["person"])
    result["decided_by"] = person_cell(fields, PACKAGE_INPUT["decided_by"])
    result["brief_ref"] = link_cell(fields, PACKAGE_INPUT["brief_ref"])
    result["allow_bundle_expansion"] = fields.get(PACKAGE_INPUT["allow_bundle_expansion"]) is True
    scope = text_cell(fields, PACKAGE_INPUT["required_scope"]) or ""
    result["required_scope"] = [line.strip() for line in scope.splitlines() if line.strip()]
    return result


def supplement_input(fields):
    return (link_cell(fields, "补充说明链接") or link_cell(fields, "依据链接"),
            text_cell(fields, "补充说明摘要"))


def coordination_input(fields):
    result = {key: text_cell(fields, column) for key, column in COORDINATION_INPUT.items()
              if key not in ("assignment_revision", "decided_by")}
    result["decided_by"] = person_cell(fields, COORDINATION_INPUT["decided_by"])
    result["assignment_revision"] = number_cell(fields, COORDINATION_INPUT["assignment_revision"])
    return {key: val for key, val in result.items() if val is not None} or None


def decision_input(fields, request):
    action = text_cell(fields, "批复结论")
    if not action:
        return None
    if not request:
        raise DemandConfigError("A native decision must cite the original machine-bound request or delivery row")
    outcome = {
        key: request.get(key)
        for key in ("board_id", "package_id", "review_id", "plan_revision", "assignment_revision")
    }
    outcome.update(
        revision=number_cell(fields, "批复版次") or 1,
        decided_by=person_cell(fields, "批复人"),
        original_text=text_cell(fields, "批复意见"),
        action=action,
    )
    if request.get("request_kind") == "delivery":
        outcome["delivery_receipt_id"] = request.get("delivery_receipt_id")
        if not outcome["delivery_receipt_id"]:
            raise DemandConfigError("A delivery review needs its original delivery receipt")
        if action not in ("accepted", "returned"):
            raise DemandConfigError("Delivery reviews accept or return the cited delivery")
    else:
        outcome["request_receipt_id"] = request["receipt_id"]
        if action not in ("approved", "declined"):
            raise DemandConfigError("Coordination reviews approve or decline the cited request")
    # The central helper binds changes to the cited request, decision version and exact plan bytes.
    return outcome


def worker_columns(table, operation, event):
    if table == "packages":
        if operation == "claim":
            return {"工作状态": "claimed"}
        if operation == "plan_doc":
            return {"计划文档链接": event["url"]}
        if operation == "heartbeat":
            return {"最近活动": event["observed_at"]}
        if operation == "handoff":
            return {"工作状态": "handoff_ready"}
        if operation == "delivery":
            return {"工作状态": "delivered", "交付链接": event["result_ref"]}
        if operation == "stage_delivery":
            return {"工作状态": "partially_delivered", "阶段交付链接": event["result_ref"],
                    "未决范围": "\n".join(event["remaining_scope"]),
                    "未决依赖": "\n".join(event["pending_dependencies"])}
    elif table == "demands":
        fields = {"承接包号": event["package_id"], "成员来源": event.get("origin", "central_assigned")}
        if event.get("origin") == "lead_expanded":
            fields.update(event["demand_fields"])
        return fields
    elif table == "reviews":
        fields = {"关联包号": event["package_id"], "请求事项": event["question"], "依据链接": event["basis"],
                  "计划版次": event["plan_revision"], "指派版次": event["assignment_revision"]}
        if event.get("delivery_kind") == "stage_delivery":
            fields.update(未决范围="\n".join(event["remaining_scope"]), 未决依赖="\n".join(event["pending_dependencies"]))
        return fields
    return {}


def encode_columns(fields, *, lark_shortcut):
    encoded = {}
    for name, value in fields.items():
        if value is not None:
            if name in SELECT and lark_shortcut:
                value = [value]
            elif name in LINKS and not lark_shortcut:
                value = {"text": value, "link": value}
        encoded[name] = value
    return encoded


def json_cell(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
