"""
Copyright © 2026 by BGEO. All rights reserved.
The program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version.
"""

import json
from dataclasses import dataclass
from typing import Any, Literal, Mapping

from psycopg import sql

from app.core.exceptions import InvalidParametersError

# SQL types emitted as ``%s::<type>``. Values stay in the parameter tuple.
ColumnType = Literal["integer", "text", "boolean", "date", "double precision", "timestamptz"]

# Allowed ``op`` values. Comparison tokens are case-sensitive; keywords are matched
# case-insensitively and emitted in this casing.
_CMP = frozenset({"=", "<>", "!=", ">", ">=", "<", "<=", "LIKE", "ILIKE"})
_GROUP = frozenset({"AND", "OR", "NOT"})
_IN = "IN"
_NOT_IN = "NOT IN"
_BETWEEN = "BETWEEN"
_IS_NULL = "IS NULL"
_IS_NOT_NULL = "IS NOT NULL"
_LIST_OPS = frozenset({_IN, _NOT_IN})
_KEYWORD_OPS = frozenset({_IN, _NOT_IN, _BETWEEN, _IS_NULL, _IS_NOT_NULL})
_TEXT_ONLY = frozenset({"LIKE", "ILIKE"})
_MAX_DEPTH = 5


@dataclass(frozen=True)
class CompiledFilter:
    """Predicate with ``%s`` placeholders, and the values to bind in that order."""

    clause: str
    params: tuple[Any, ...]


def parse_filter(raw: str | dict | None) -> dict | None:
    """Parse a ``filter`` query value into a dict, or ``None`` when omitted."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InvalidParametersError(f"Invalid filter JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise InvalidParametersError("filter must be a JSON object")
    return data


def compile_filter(
    node: dict | None,
    columns: Mapping[str, ColumnType],
    *,
    alias: str | None = None,
) -> CompiledFilter | None:
    """Compile a filter tree into a SQL predicate and its bound parameters.

    ``columns`` maps a field name the client sends to a SQL type, for example
    ``{"state": "integer", "work_order": "text"}``. ``alias`` qualifies every
    column (``"m"."state"``) when the query has more than one FROM item.
    ``None`` means there is no filter.

    ``op`` is the SQL operator, taken from a fixed allowlist:

    - groups: ``AND``, ``OR``, ``NOT`` (``NOT`` takes one child in ``filters``)
    - comparisons: ``=``, ``<>``, ``!=``, ``>``, ``>=``, ``<``, ``<=``, ``LIKE``,
      ``ILIKE``, ``IN``, ``NOT IN``, ``BETWEEN``, ``IS NULL``, ``IS NOT NULL``

    Keywords are matched case-insensitively. Comparison symbols are exact.
    """
    if node is None:
        return None
    clause, params = _compile(node, columns, alias, depth=1)
    return CompiledFilter(clause.as_string(None), tuple(params))


def _normalize_op(op: object) -> str:
    if not isinstance(op, str) or not op:
        raise InvalidParametersError("Each filter requires an 'op'")
    upper = op.upper()
    if upper in _GROUP or upper in _KEYWORD_OPS:
        return upper
    if op in _CMP:
        return op
    if upper in _TEXT_ONLY:
        return upper
    raise InvalidParametersError(f"Unknown filter op '{op}'")


def _compile(
    node: object,
    columns: Mapping[str, ColumnType],
    alias: str | None,
    depth: int,
) -> tuple[sql.Composable, list[Any]]:
    if depth > _MAX_DEPTH:
        raise InvalidParametersError(f"Filter is nested more than {_MAX_DEPTH} levels deep")
    if not isinstance(node, dict):
        raise InvalidParametersError("Each filter must be an object")
    op = _normalize_op(node.get("op"))
    if op in _GROUP:
        return _compile_group(node, op, columns, alias, depth)
    return _compile_leaf(node, op, columns, alias)


def _compile_group(
    node: dict,
    op: str,
    columns: Mapping[str, ColumnType],
    alias: str | None,
    depth: int,
) -> tuple[sql.Composable, list[Any]]:
    children = node.get("filters")
    if not isinstance(children, list) or not children:
        raise InvalidParametersError(f"'{op}' expects a non-empty filters list")
    if op == "NOT" and len(children) != 1:
        raise InvalidParametersError("'NOT' expects exactly one filter")

    parts: list[sql.Composable] = []
    params: list[Any] = []
    for child in children:
        clause, child_params = _compile(child, columns, alias, depth + 1)
        parts.append(clause)
        params.extend(child_params)

    if op == "NOT":
        return sql.SQL("(NOT ({}))").format(parts[0]), params
    if len(parts) == 1:
        return parts[0], params
    joiner = sql.SQL(f" {op} ")
    return sql.SQL("({})").format(joiner.join(parts)), params


def _compile_leaf(
    node: dict,
    op: str,
    columns: Mapping[str, ColumnType],
    alias: str | None,
) -> tuple[sql.Composable, list[Any]]:
    field = node.get("field")
    if not isinstance(field, str):
        raise InvalidParametersError("A comparison requires a 'field'")
    if field not in columns:
        raise InvalidParametersError(f"Unknown filter field '{field}'")

    ident = sql.Identifier(alias, field) if alias else sql.Identifier(field)
    if op in (_IS_NULL, _IS_NOT_NULL):
        keyword = sql.SQL("NULL" if op == _IS_NULL else "NOT NULL")
        return sql.SQL("{} IS {}").format(ident, keyword), []
    if op in _TEXT_ONLY and columns[field] != "text":
        raise InvalidParametersError(f"Filter field '{field}' does not support '{op}'")
    values = _values(field, op, node.get("value"))
    return _predicate(ident, op, columns[field], len(values)), values


def _values(field: str, op: str, value: Any) -> list[Any]:
    if op in _LIST_OPS:
        if not isinstance(value, list) or not value:
            raise InvalidParametersError(f"Filter field '{field}' with '{op}' expects a non-empty list")
        return list(value)
    if op == _BETWEEN:
        if not isinstance(value, list) or len(value) != 2:
            raise InvalidParametersError(f"Filter field '{field}' with 'BETWEEN' expects a list of two values")
        return list(value)
    if value is None:
        raise InvalidParametersError(f"Filter field '{field}' requires a value; use 'IS NULL' to match NULL")
    return [value]


def _predicate(ident: sql.Identifier, op: str, sql_type: str, count: int) -> sql.Composable:
    placeholder = sql.SQL("{}::{}").format(sql.Placeholder(), sql.SQL(sql_type))
    if op in _LIST_OPS:
        placeholders = sql.SQL(", ").join(placeholder for _ in range(count))
        return sql.SQL("{} {} ({})").format(ident, sql.SQL(op), placeholders)
    if op == _BETWEEN:
        return sql.SQL("{} BETWEEN {} AND {}").format(ident, placeholder, placeholder)
    return sql.SQL("{} {} {}").format(ident, sql.SQL(op), placeholder)
