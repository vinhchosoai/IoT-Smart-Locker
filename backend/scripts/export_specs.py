"""Sinh tu dong DDL vat ly (MySQL/SQLite) va dac ta REST API tu ORM + FastAPI OpenAPI.

Chay: .venv/Scripts/python.exe backend/scripts/export_specs.py
Dau ra:
  - docs/generated_physical_schema.sql
  - docs/generated_api_spec.md
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Dam bao import app khong phu thuoc ket noi MySQL
os.environ.setdefault("DATABASE_URL", "sqlite:///./tmp_spec_export.db")

from sqlalchemy.dialects import mysql, sqlite  # noqa: E402
from sqlalchemy.schema import CreateIndex, CreateTable  # noqa: E402

from backend.app.db import Base  # noqa: E402
from backend.app import models  # noqa: F401, E402
from backend.app.main import app  # noqa: E402

DOCS_DIR = PROJECT_ROOT / "docs"
DDL_OUT = DOCS_DIR / "generated_physical_schema.sql"
API_OUT = DOCS_DIR / "generated_api_spec.md"

# Bo sung cac ma trang thai RFC 9110 phat sinh trong service/dependency ngoai OpenAPI mac dinh
ENDPOINT_EXTRA_STATUS: dict[tuple[str, str], list[str]] = {
    ("POST", "/api/auth/login"): ["200 OK", "401 Unauthorized", "422 Unprocessable Entity"],
    ("GET", "/api/auth/me"): ["200 OK", "401 Unauthorized"],
    ("POST", "/api/kiosk/deposit"): [
        "200 OK",
        "400 Bad Request (anh loi/mo/khong thay mat)",
        "401 Unauthorized (sai X-Kiosk-Key)",
        "409 Conflict (khuon mat dang co phien ACTIVE/PENDING_PICKUP)",
        "429 Too Many Requests",
        "503 Service Unavailable (het tu kha dung hoac MQTT/ACK loi)",
    ],
    ("POST", "/api/kiosk/retrieve"): [
        "200 OK (chuyen PENDING_PICKUP)",
        "400 Bad Request (anh loi/mo/khong thay mat)",
        "401 Unauthorized (khong khop mat hoac sai X-Kiosk-Key)",
        "404 Not Found",
        "429 Too Many Requests",
        "503 Service Unavailable (MQTT/ACK loi)",
    ],
    ("POST", "/api/kiosk/call-staff"): [
        "200 OK",
        "401 Unauthorized (sai X-Kiosk-Key)",
        "404 Not Found (locker_id khong ton tai)",
        "429 Too Many Requests",
    ],
    ("GET", "/api/lockers"): ["200 OK"],
    ("POST", "/api/lockers"): [
        "201 Created",
        "401 Unauthorized",
        "403 Forbidden (chi ADMIN)",
        "409 Conflict (trung id hoac locker_number)",
    ],
    ("PATCH", "/api/lockers/{locker_id}"): [
        "200 OK",
        "401 Unauthorized",
        "403 Forbidden (STAFF doi locker_number)",
        "404 Not Found",
        "409 Conflict (tu dang giu do hoac trung locker_number)",
    ],
    ("DELETE", "/api/lockers/{locker_id}"): [
        "200 OK",
        "401 Unauthorized",
        "403 Forbidden (chi ADMIN)",
        "404 Not Found",
        "409 Conflict (tu dang OCCUPIED / co phien hoat dong)",
    ],
    ("POST", "/api/lockers/{locker_id}/emergency-open"): [
        "200 OK",
        "401 Unauthorized",
        "403 Forbidden",
        "404 Not Found",
        "503 Service Unavailable (MQTT/ACK loi)",
    ],
    ("GET", "/api/users"): ["200 OK", "401 Unauthorized", "403 Forbidden (chi ADMIN)"],
    ("POST", "/api/users"): [
        "201 Created",
        "401 Unauthorized",
        "403 Forbidden (chi ADMIN)",
        "409 Conflict (trung username)",
    ],
    ("PATCH", "/api/users/{user_id}"): [
        "200 OK",
        "400 Bad Request (tu khoa tai khoan dang dang nhap)",
        "401 Unauthorized",
        "403 Forbidden (chi ADMIN)",
        "404 Not Found",
    ],
    ("DELETE", "/api/users/{user_id}"): [
        "200 OK",
        "400 Bad Request (tu xoa tai khoan dang dang nhap)",
        "401 Unauthorized",
        "403 Forbidden (chi ADMIN)",
        "404 Not Found",
    ],
    ("GET", "/api/logs"): ["200 OK", "401 Unauthorized", "403 Forbidden (chi ADMIN)"],
    ("GET", "/api/health"): ["200 OK"],
}

ENDPOINT_AUTH_DESC: dict[tuple[str, str], str] = {
    ("POST", "/api/auth/login"): "Cong khai (username/password)",
    ("GET", "/api/auth/me"): "Bearer JWT (ADMIN / STAFF)",
    ("POST", "/api/kiosk/deposit"): "Header X-Kiosk-Key (neu cau hinh) + Rate Limit IP",
    ("POST", "/api/kiosk/retrieve"): "Header X-Kiosk-Key (neu cau hinh) + Rate Limit IP",
    ("POST", "/api/kiosk/call-staff"): "Header X-Kiosk-Key (neu cau hinh) + Rate Limit IP",
    ("GET", "/api/lockers"): "Cong khai (Kiosk & Dashboard doc trang thai)",
    ("POST", "/api/lockers"): "Bearer JWT (chi ADMIN)",
    ("PATCH", "/api/lockers/{locker_id}"): "Bearer JWT (STAFF / ADMIN; doi so tu chi ADMIN)",
    ("DELETE", "/api/lockers/{locker_id}"): "Bearer JWT (chi ADMIN)",
    ("POST", "/api/lockers/{locker_id}/emergency-open"): "Bearer JWT (STAFF / ADMIN)",
    ("GET", "/api/users"): "Bearer JWT (chi ADMIN)",
    ("POST", "/api/users"): "Bearer JWT (chi ADMIN)",
    ("PATCH", "/api/users/{user_id}"): "Bearer JWT (chi ADMIN)",
    ("DELETE", "/api/users/{user_id}"): "Bearer JWT (chi ADMIN)",
    ("GET", "/api/logs"): "Bearer JWT (chi ADMIN)",
    ("GET", "/api/health"): "Cong khai",
}


def generate_ddl() -> str:
    lines: list[str] = [
        "-- IoT Smart Locker Physical Schema (tu dong xuat tu backend/app/models.py)",
        "-- Gom 4 bang: users, lockers, sessions, action_logs va cac chi muc toi uu truy van.",
        "",
        "-- ============================================================================",
        "-- PHAN 1: MYSQL 8.0 DDL (InnoDB, utf8mb4)",
        "-- ============================================================================",
        "",
    ]
    mysql_dialect = mysql.dialect()
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=mysql_dialect)).strip()
        lines.append(ddl + ";")
        lines.append("")
        for idx in sorted(table.indexes, key=lambda x: x.name or ""):
            idx_ddl = str(CreateIndex(idx).compile(dialect=mysql_dialect)).strip()
            lines.append(idx_ddl + ";")
        lines.append("")

    lines.extend(
        [
            "-- ============================================================================",
            "-- PHAN 2: SQLITE DDL (WAL mode duoc bat trong backend/app/db.py)",
            "-- ============================================================================",
            "",
        ]
    )
    sqlite_dialect = sqlite.dialect()
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=sqlite_dialect)).strip()
        lines.append(ddl + ";")
        lines.append("")
        for idx in sorted(table.indexes, key=lambda x: x.name or ""):
            idx_ddl = str(CreateIndex(idx).compile(dialect=sqlite_dialect)).strip()
            lines.append(idx_ddl + ";")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _schema_name(schema_obj: dict | None) -> str:
    if not schema_obj:
        return "None"
    if "$ref" in schema_obj:
        return schema_obj["$ref"].split("/")[-1]
    if schema_obj.get("type") == "array":
        return f"List[{_schema_name(schema_obj.get('items'))}]"
    return str(schema_obj.get("type", "object"))


def generate_api_spec() -> str:
    spec = app.openapi()
    lines: list[str] = [
        f"# ĐẶC TẢ REST API HỆ THỐNG IOT SMART LOCKER (v{spec.get('info', {}).get('version', '1.2.0')})",
        "",
        "Tài liệu này được trích xuất tự động từ mã nguồn FastAPI (`backend/app/main.py` và `backend/app/routers/*`).",
        "",
        "## 1. Bảng tổng hợp các Endpoint",
        "",
        "| Method | Endpoint | Nhóm | Phân quyền / Bảo vệ | Request Body / Query | Response 2xx | Mã trạng thái HTTP |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    paths = spec.get("paths", {})
    for path, methods in paths.items():
        for method_lower, op in methods.items():
            method = method_lower.upper()
            tags = ", ".join(op.get("tags", [])) or "System"
            auth_desc = ENDPOINT_AUTH_DESC.get((method, path), "Bearer JWT")

            req_parts: list[str] = []
            for param in op.get("parameters", []):
                req_parts.append(f"`{param['name']}` ({param['in']})")
            req_body = op.get("requestBody", {}).get("content", {})
            if "application/json" in req_body:
                req_parts.append(_schema_name(req_body["application/json"].get("schema")))
            elif "multipart/form-data" in req_body:
                req_parts.append("`multipart/form-data` (`file`)")
            req_str = ", ".join(req_parts) if req_parts else "Khong"

            resp_2xx = "JSON"
            for code in ("200", "201"):
                if code in op.get("responses", {}):
                    content = op["responses"][code].get("content", {})
                    if "application/json" in content:
                        resp_2xx = _schema_name(content["application/json"].get("schema"))
                    break

            statuses = ENDPOINT_EXTRA_STATUS.get((method, path))
            if statuses is None:
                statuses = [f"{k}" for k in op.get("responses", {}).keys()]
            status_str = "<br>".join(statuses)

            lines.append(
                f"| `{method}` | `{path}` | {tags} | {auth_desc} | {req_str} | `{resp_2xx}` | {status_str} |"
            )

    lines.extend(["", "## 2. Chi tiết Schema Dữ liệu (Pydantic Models)", ""])
    schemas = spec.get("components", {}).get("schemas", {})
    for name in sorted(schemas.keys()):
        if name in ("HTTPValidationError", "ValidationError"):
            continue
        sch = schemas[name]
        props = sch.get("properties", {})
        required = set(sch.get("required", []))
        lines.append(f"### `{name}`")
        lines.append("")
        if not props:
            lines.append("- Kiểu dữ liệu không có thuộc tính con.")
            lines.append("")
            continue
        lines.append("| Trường | Kiểu | Bắt buộc | Ghi chú |")
        lines.append("| :--- | :--- | :---: | :--- |")
        for prop_name, prop_def in props.items():
            if "$ref" in prop_def:
                ptype = prop_def["$ref"].split("/")[-1]
            elif "anyOf" in prop_def:
                ptype = " | ".join(_schema_name(sub) for sub in prop_def["anyOf"])
            else:
                ptype = _schema_name(prop_def)
            req_flag = "Co" if prop_name in required else "Tuy chon"
            desc = prop_def.get("description") or ""
            if "default" in prop_def:
                desc = f"{desc} (mac dinh: `{prop_def['default']}`)".strip()
            lines.append(f"| `{prop_name}` | `{ptype}` | {req_flag} | {desc} |")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    DDL_OUT.write_text(generate_ddl(), encoding="utf-8")
    API_OUT.write_text(generate_api_spec(), encoding="utf-8")
    print(f"[OK] Da xuat {DDL_OUT}")
    print(f"[OK] Da xuat {API_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
