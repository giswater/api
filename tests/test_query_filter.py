"""
Copyright © 2026 by BGEO. All rights reserved.
The program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version.
"""

import pytest
from psycopg import sql

from app.core.exceptions import InvalidParametersError
from app.utils.query_filter import CompiledFilter, compile_filter, parse_filter

COLUMNS = {
    "state": "integer",
    "expl_id": "integer",
    "dma_id": "integer",
    "work_order": "text",
    "active": "boolean",
    "mincut_date": "date",
    "depth": "double precision",
}


def test_and_or_tree_compiles_to_bound_predicate():
    compiled = compile_filter(
        {
            "op": "AND",
            "filters": [
                {"field": "state", "op": "=", "value": 1},
                {
                    "op": "OR",
                    "filters": [
                        {"field": "expl_id", "op": "IN", "value": [1, 2]},
                        {"field": "dma_id", "op": "=", "value": 10},
                    ],
                },
            ],
        },
        COLUMNS,
        alias="m",
    )

    assert compiled == CompiledFilter(
        '("m"."state" = %s::integer AND ("m"."expl_id" IN (%s::integer, %s::integer) OR "m"."dma_id" = %s::integer))',
        (1, 1, 2, 10),
    )


def test_keyword_ops_are_case_insensitive():
    compiled = compile_filter(
        {
            "op": "and",
            "filters": [
                {"field": "work_order", "op": "ilike", "value": "%pipe%"},
                {"field": "state", "op": "in", "value": [1, 2]},
            ],
        },
        COLUMNS,
    )

    assert compiled == CompiledFilter(
        '("work_order" ILIKE %s::text AND "state" IN (%s::integer, %s::integer))',
        ("%pipe%", 1, 2),
    )


def test_values_stay_out_of_the_sql_string():
    compiled = compile_filter(
        {"field": "work_order", "op": "ILIKE", "value": "O'Hare %s); DROP TABLE om_mincut;--"},
        COLUMNS,
    )

    assert compiled == CompiledFilter(
        '"work_order" ILIKE %s::text',
        ("O'Hare %s); DROP TABLE om_mincut;--",),
    )
    query = sql.SQL("SELECT id FROM {schema}.om_mincut WHERE {}").format(
        sql.SQL(compiled.clause),
        schema=sql.Identifier("ws_40"),
    )
    rendered = query.as_string(None)
    assert rendered == 'SELECT id FROM "ws_40".om_mincut WHERE "work_order" ILIKE %s::text'


def test_null_between_and_not():
    compiled = compile_filter(
        {
            "op": "AND",
            "filters": [
                {"field": "work_order", "op": "IS NULL"},
                {"field": "mincut_date", "op": "BETWEEN", "value": ["2024-01-01", "2024-12-31"]},
                {"op": "NOT", "filters": [{"field": "active", "op": "=", "value": False}]},
            ],
        },
        COLUMNS,
    )

    assert compiled == CompiledFilter(
        '("work_order" IS NULL AND "mincut_date" BETWEEN %s::date AND %s::date AND (NOT ("active" = %s::boolean)))',
        ("2024-01-01", "2024-12-31", False),
    )


def test_not_equal_accepts_both_sql_forms():
    for op in ("<>", "!="):
        compiled = compile_filter({"field": "state", "op": op, "value": 0}, COLUMNS)
        assert compiled == CompiledFilter(f'"state" {op} %s::integer', (0,))


def test_not_in_compiles_like_in():
    compiled = compile_filter({"field": "expl_id", "op": "NOT IN", "value": [3, 4]}, COLUMNS)
    assert compiled == CompiledFilter(
        '"expl_id" NOT IN (%s::integer, %s::integer)',
        (3, 4),
    )


def test_none_means_no_filter():
    assert compile_filter(None, COLUMNS) is None
    assert parse_filter(None) is None
    assert parse_filter("") is None
    assert parse_filter('{"field": "state", "op": "=", "value": 1}') == {
        "field": "state",
        "op": "=",
        "value": 1,
    }
    with pytest.raises(InvalidParametersError, match="JSON object"):
        parse_filter("[1]")
    with pytest.raises(InvalidParametersError, match="Invalid filter JSON"):
        parse_filter("{")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"field": "deleted", "op": "=", "value": 1}, "Unknown filter field 'deleted'"),
        ({"field": "state", "op": "=", "value": None}, "use 'IS NULL'"),
        ({"field": "state", "op": "ILIKE", "value": "%a%"}, "does not support 'ILIKE'"),
        ({"field": "expl_id", "op": "IN", "value": []}, "non-empty list"),
        ({"field": "expl_id", "op": "NOT IN", "value": []}, "non-empty list"),
        (
            {
                "op": "NOT",
                "filters": [
                    {"field": "state", "op": "=", "value": 1},
                    {"field": "state", "op": "=", "value": 2},
                ],
            },
            "exactly one",
        ),
        ({"field": "state", "op": "bogus", "value": 1}, "Unknown filter op 'bogus'"),
        ({"field": "state", "op": "==", "value": 1}, "Unknown filter op '=='"),
        ("{", "Each filter must be an object"),
    ],
)
def test_rejects_bad_filters(payload, message):
    with pytest.raises(InvalidParametersError, match=message):
        compile_filter(payload, COLUMNS)


def test_rejects_deep_trees():
    node: dict = {"field": "state", "op": "=", "value": 1}
    for _ in range(5):
        node = {"op": "AND", "filters": [node]}
    with pytest.raises(InvalidParametersError, match="nested more than 5"):
        compile_filter(node, COLUMNS)
