from __future__ import annotations

import re
from typing import Any

import requests

from app.core.config import get_settings
from app.services.wecom_notifier import _get_access_token, _invalidate_token


class WeComDirectoryError(RuntimeError):
    pass


def _friendly_error(code: int, message: str) -> str:
    if code == 60020:
        match = re.search(r"from ip:\s*([0-9.]+)", message)
        ip = match.group(1) if match else "当前服务器公网 IP"
        return f"企业微信拒绝了服务器 IP {ip}，请到应用管理 → 企业可信IP 添加该 IP"
    if code == 60011:
        return "企业微信应用没有通讯录读取权限，请给应用开通通讯录/成员信息读取权限"
    if code in {40013, 40001, 41002}:
        return f"企业微信应用配置无效：{code} {message}"
    return f"企业微信通讯录接口失败：{code} {message}"


def _api_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    for attempt in range(2):
        token = _get_access_token(force=attempt > 0)
        response = requests.get(
            f"https://qyapi.weixin.qq.com/cgi-bin/{path}",
            params={**params, "access_token": token},
            timeout=max(1, settings.wecom_timeout_seconds),
        )
        if response.status_code != 200:
            raise WeComDirectoryError(f"企业微信通讯录 HTTP {response.status_code}")
        payload = response.json()
        code = int(payload.get("errcode") or 0)
        if code == 0:
            return payload
        if code in {40014, 41001, 42001} and attempt == 0:
            _invalidate_token()
            continue
        raise WeComDirectoryError(_friendly_error(code, str(payload.get("errmsg") or "")))
    raise WeComDirectoryError("企业微信通讯录接口失败")


def list_wecom_members() -> list[dict[str, Any]]:
    departments = _api_get("department/list", {}).get("department") or []
    department_ids = [item.get("id") for item in departments if item.get("id") is not None] or [1]
    members: dict[str, dict[str, Any]] = {}
    for department_id in department_ids:
        payload = _api_get("user/list", {"department_id": department_id, "fetch_child": 1})
        for item in payload.get("userlist") or []:
            userid = str(item.get("userid") or "").strip()
            if not userid:
                continue
            status = item.get("status")
            if status is not None and int(status) != 1:
                continue
            members[userid] = {
                "userid": userid,
                "name": str(item.get("name") or "").strip(),
                "alias": str(item.get("alias") or "").strip(),
                "english_name": str(item.get("english_name") or "").strip(),
                "mobile": str(item.get("mobile") or "").strip(),
            }
    return list(members.values())


def _clean(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "").strip().lower())


def _name_keys(value: object) -> set[str]:
    text = _clean(value)
    if not text:
        return set()
    keys = {text}
    without_notes = re.sub(r"[（(].*?[）)]", "", text)
    if without_notes:
        keys.add(without_notes)
    for part in re.split(r"--+|-", without_notes):
        if part:
            keys.add(part)
    return keys


def match_wecom_members(
    system_users: list[dict[str, Any]],
    members: list[dict[str, Any]],
) -> dict[str, Any]:
    by_key: dict[str, set[str]] = {}
    member_by_id = {str(item["userid"]): item for item in members if item.get("userid")}
    for member in members:
        userid = str(member.get("userid") or "")
        if not userid:
            continue
        keys = {
            _clean(userid),
            _clean(member.get("alias")),
            _clean(member.get("name")),
            _clean(member.get("english_name")),
        }
        for key in keys:
            if key:
                by_key.setdefault(key, set()).add(userid)

    updates: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    skipped_existing = 0
    for user in system_users:
        if str(user.get("wecom_user_id") or "").strip():
            skipped_existing += 1
            continue
        keys = {
            _clean(user.get("username")),
            *_name_keys(user.get("report_person_name")),
        }
        keys.discard("")
        candidates: set[str] = set()
        for key in keys:
            candidates.update(by_key.get(key, set()))
        if len(candidates) == 1:
            userid = next(iter(candidates))
            updates.append({
                "user_id": user.get("id"),
                "username": user.get("username"),
                "report_person_name": user.get("report_person_name"),
                "wecom_user_id": userid,
                "wecom_name": member_by_id.get(userid, {}).get("name", ""),
            })
        elif len(candidates) > 1:
            ambiguous.append({
                "username": user.get("username"),
                "report_person_name": user.get("report_person_name"),
                "candidates": sorted(
                    f"{member_by_id.get(userid, {}).get('name', '')}({userid})"
                    for userid in candidates
                ),
            })
        else:
            unmatched.append({
                "username": user.get("username"),
                "report_person_name": user.get("report_person_name"),
            })
    return {
        "matched": len(updates),
        "ambiguous": len(ambiguous),
        "unmatched": len(unmatched),
        "skipped_existing": skipped_existing,
        "updates": updates,
        "ambiguous_users": ambiguous,
        "unmatched_users": unmatched,
    }


def sync_user_wecom_ids(system_users: list[dict[str, Any]]) -> dict[str, Any]:
    members = list_wecom_members()
    result = match_wecom_members(system_users, members)
    result["member_count"] = len(members)
    return result
