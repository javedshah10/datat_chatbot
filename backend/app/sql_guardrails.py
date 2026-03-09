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

    if not isinstance(expr, (exp.Select, exp.Union)):
        raise SQLValidationError("Only SELECT/UNION SELECT statements are allowed")

    tables = list(expr.find_all(exp.Table))
    if not tables:
        raise SQLValidationError("Query must reference one allowed table")
    table_refs = {t.name for t in tables}
    if table_refs != {table_name}:
        raise SQLValidationError(f"Only table '{table_name}' is allowed")

    # Reject SELECT * but allow COUNT(*) style aggregate stars.
    for select_node in expr.find_all(exp.Select):
        if any(isinstance(item, exp.Star) for item in select_node.expressions):
            raise SQLValidationError("SELECT * is not allowed")

    allowed_set = set(allowed_columns)
    allowed_lower = {c.lower() for c in allowed_columns}
    select_aliases = {
        alias.alias
        for alias in expr.find_all(exp.Alias)
        if isinstance(alias.alias, str) and alias.alias
    }
    select_aliases_lower = {a.lower() for a in select_aliases}
    for column in expr.find_all(exp.Column):
        col_name = column.name
        # Allow unqualified references to SELECT aliases in ORDER BY/GROUP BY.
        if not column.table and (
            col_name in select_aliases or col_name.lower() in select_aliases_lower
        ):
            continue
        if col_name not in allowed_set and col_name.lower() not in allowed_lower:
            raise SQLValidationError(f"Column '{column.name}' is not allowed")

    notes: List[str] = []

    if isinstance(expr, exp.Select):
        if len(expr.expressions) > max_cols:
            expr.set("expressions", expr.expressions[:max_cols])
            notes.append(f"Trimmed selected columns to first {max_cols}.")
    else:
        # UNION projection trimming is not deterministic at AST level; output is clamped post-execution.
        notes.append("UNION query detected; output columns will be clamped post-execution.")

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
