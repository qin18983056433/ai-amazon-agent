from app.services.wecom_directory import _friendly_error, match_wecom_members


def test_matches_by_username_alias_or_full_name():
    users = [
        {"id": 1, "username": "zhangsan", "report_person_name": "张三", "wecom_user_id": None},
        {"id": 2, "username": "lisi", "report_person_name": "李四--运营", "wecom_user_id": None},
    ]
    members = [
        {"userid": "zhangsan", "name": "张三", "alias": "zhangsan"},
        {"userid": "lisi-id", "name": "李四", "alias": "lisi"},
    ]

    result = match_wecom_members(users, members)

    assert result["matched"] == 2
    assert {item["wecom_user_id"] for item in result["updates"]} == {"zhangsan", "lisi-id"}
    assert result["ambiguous"] == 0
    assert result["unmatched"] == 0


def test_duplicate_names_are_not_auto_filled():
    users = [{"id": 1, "username": "wangwu", "report_person_name": "王五", "wecom_user_id": None}]
    members = [
        {"userid": "wangwu-1", "name": "王五", "alias": ""},
        {"userid": "wangwu-2", "name": "王五", "alias": ""},
    ]

    result = match_wecom_members(users, members)

    assert result["matched"] == 0
    assert result["ambiguous"] == 1
    assert len(result["ambiguous_users"][0]["candidates"]) == 2


def test_existing_mapping_is_not_overwritten_and_unmatched_is_reported():
    users = [
        {"id": 1, "username": "mapped", "report_person_name": "已映射", "wecom_user_id": "keep-id"},
        {"id": 2, "username": "unknown", "report_person_name": "找不到", "wecom_user_id": None},
    ]

    result = match_wecom_members(users, [{"userid": "other", "name": "其他人", "alias": ""}])

    assert result["skipped_existing"] == 1
    assert result["matched"] == 0
    assert result["unmatched"] == 1
    assert result["updates"] == []


def test_permission_errors_are_actionable():
    assert "58.20.44.75" in _friendly_error(60020, "not allow to access from your ip, from ip: 58.20.44.75")
    assert "通讯录读取权限" in _friendly_error(60011, "no privilege")
