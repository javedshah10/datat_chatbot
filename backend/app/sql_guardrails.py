from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence

from sqlglot import exp, parse_one


class SQLValidationError(ValueError):
    pass


@dataclass
class SQLGuardrailResult:
    enforced_sql: str
    enforcement_notes: List[str]


def enforce_sql_contract(
    raw_sql: str,
    table_name: str,
    allowed_columns: Sequence[str],
    max_rows: int,
    max_cols: int,
) -> SQLGuardrailResult:
    sql = raw_sql.strip().strip(";")
    if ";" in sql:
        raise SQLValidationError("Multiple statements are not allowed")

    try:
        expr = parse_one(sql, dialect="postgres")
    except Exception as exc:  # pragma: no cover
        raise SQLValidationError(f"Could not parse SQL: {exc}") from exc

    if not isinstance(expr, exp.Select):
        raise SQLValidationError("Only SELECT statements are allowed")

    tables = list(expr.find_all(exp.Table))
    if len(tables) != 1:
        raise SQLValidationError("Query must reference exactly one table")

    table_ref = tables[0].name
    if table_ref != table_name:
        raise SQLValidationError(f"Only table '{table_name}' is allowed")

    if any(True for _ in expr.find_all(exp.Star)):
        raise SQLValidationError("SELECT * is not allowed")

    allowed_set = set(allowed_columns)
    for column in expr.find_all(exp.Column):
        if column.name not in allowed_set:
            raise SQLValidationError(f"Column '{column.name}' is not allowed")

    notes: List[str] = []

    if len(expr.expressions) > max_cols:
        expr.set("expressions", expr.expressions[:max_cols])
        notes.append(f"Trimmed selected columns to first {max_cols}.")

    limit_expr = expr.args.get("limit")
    if limit_expr is None:
        expr = expr.limit(max_rows)
        notes.append(f"Added LIMIT {max_rows}.")
    else:
        existing = getattr(limit_expr.args.get("expression"), "name", None)
        try:
            existing_int = int(existing)
        except (TypeError, ValueError):
            existing_int = max_rows + 1

        if existing_int > max_rows:
            expr = expr.limit(max_rows)
            notes.append(f"Clamped LIMIT to {max_rows}.")

    return SQLGuardrailResult(enforced_sql=expr.sql(dialect="postgres"), enforcement_notes=notes)
