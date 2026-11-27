# Copyright 2024-2026 Firefly Software Foundation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Unit tests for SemanticCompiler (compile + bind)."""

from __future__ import annotations

from flyquery.core.services.semantic.compiler import MetricFlowCompiler, SemanticCompiler
from flyquery.core.services.semantic.yaml_schema import validate_metric_yaml


def _compile(yaml_str: str, **kwargs: object) -> str:
    return SemanticCompiler.compile(validate_metric_yaml(yaml_str), **kwargs)


def test_back_compat_alias() -> None:
    assert MetricFlowCompiler is SemanticCompiler


def test_simple_sum_with_slots() -> None:
    sql = _compile(
        "metric:\n  name: total_revenue\n  type: simple\n  type_params:\n"
        "    measure: {name: amt, agg: sum, expr: orders.amount}\n"
        "    filter: \"orders.status = 'OK'\"\n  group_by: [orders.region]\n"
    )
    assert "SUM(orders.amount) AS total_revenue" in sql
    assert "FROM orders" in sql
    assert "WHERE orders.status = 'OK'" in sql
    assert "{extra_filter_clause}" in sql
    assert "{group_by_append}" in sql
    assert "GROUP BY orders.region" in sql


def test_simple_no_group_by_still_has_slot() -> None:
    sql = _compile(
        "metric:\n  name: c\n  type: simple\n  type_params:\n"
        "    measure: {name: id, agg: count, expr: orders.id}\n"
    )
    assert "COUNT(orders.id) AS c" in sql
    assert "{group_by_append}" in sql
    assert "GROUP BY" not in sql


def test_count_distinct() -> None:
    sql = _compile(
        "metric:\n  name: c\n  type: simple\n  type_params:\n"
        "    measure: {name: id, agg: count_distinct, expr: orders.id}\n"
    )
    assert "COUNT(DISTINCT orders.id) AS c" in sql


def test_ratio() -> None:
    sql = _compile(
        "metric:\n  name: win_rate\n  type: ratio\n  type_params:\n"
        "    numerator: {name: w, agg: count, expr: deals.id}\n"
        "    denominator: {name: t, agg: count, expr: deals.id}\n"
    )
    assert "NULLIF(" in sql
    assert "AS win_rate" in sql
    assert "FROM deals" in sql


def test_cumulative() -> None:
    sql = _compile(
        "metric:\n  name: mtd\n  type: cumulative\n  type_params:\n"
        "    measure: {name: a, agg: sum, expr: orders.amt}\n"
        "    window: 30\n    grain: day\n    time_column: orders.dt\n"
    )
    assert "DATE_TRUNC('day', orders.dt)" in sql
    assert "ORDER BY bucket" in sql


async def test_derived_joins_parent_aggregates_at_their_declared_grain() -> None:
    import duckdb
    import pytest

    from flyquery.core.services.execution.ast_classifier import AstClassifier
    from flyquery.core.services.execution.scope_guard import ScopeGuard, ScopeGuardError

    for groups, expected in [
        ([], [(18,)]),
        (["region"], [("east", 13), ("west", 5), ("zz", None), (None, 0)]),
    ]:
        parents = {}
        for name, table in (("revenue", "orders"), ("cost", "expenses")):
            yaml = (
                f"metric:\n  name: {name}\n  group_by: {groups!r}\n  type_params:\n"
                f"    measure: {{name: amount, agg: sum, expr: {table}.amount}}\n"
                f"    filter: {table}.posted\n"
            )
            parents[name] = dict(
                name=name,
                definition_yaml=yaml,
                status="PUBLISHED",
                compiled_sql_template=_compile(yaml, resolve_dimension=lambda key, _: key),
            )
        definition = validate_metric_yaml(
            f"metric:\n  name: margin\n  type: derived\n  group_by: {groups!r}\n  type_params:\n"
            "    expr: revenue - cost\n    metrics: [{name: revenue}, {name: cost}]\n"
        )

        async def read_parent(name, published=parents):
            return published[name]

        sql = await SemanticCompiler.compile_derived(definition, read_parent)
        bound = SemanticCompiler.bind(sql)
        classification = AstClassifier().classify(bound)
        assert set(classification.table_refs) == {"orders", "expenses"}
        scope = dict(
            classification=classification,
            scopes={"flyquery.query:read"},
            table_kinds_by_name={"orders": "UPLOADED", "expenses": "UPLOADED"},
            dataset_of_table={"orders": "finance", "expenses": "finance"},
        )
        ScopeGuard().check(dataset_allowlist={"finance"}, **scope)
        with pytest.raises(ScopeGuardError):
            ScopeGuard().check(dataset_allowlist={"unrelated"}, **scope)
        with duckdb.connect() as connection:
            for table, rows in [
                (
                    "orders",
                    [
                        (5, "east", True),
                        (12, "east", True),
                        (9, "west", True),
                        (20, "east", False),
                        (1, None, True),
                    ],
                ),
                ("expenses", [(4, "east", True), (4, "west", True), (0, "zz", True), (1, None, True)]),
            ]:
                connection.execute(f"CREATE TABLE {table}(amount INTEGER, region VARCHAR, posted BOOLEAN)")
                connection.executemany(f"INSERT INTO {table} VALUES (?, ?, ?)", rows)
            result = connection.execute(bound).fetchall()
        assert set(result) == set(expected)


def test_resolve_table_for_bare_column() -> None:
    sql = _compile(
        "metric:\n  name: oc\n  type: simple\n  type_params:\n"
        "    measure: {name: id, agg: count, expr: order_id}\n",
        resolve_table=lambda col, ds=None: "orders",
    )
    assert "FROM orders" in sql
    assert "FROM order_id" not in sql


def test_resolve_dimension_in_group_by() -> None:
    sql = _compile(
        "metric:\n  name: r\n  type: simple\n  type_params:\n"
        "    measure: {name: amt, agg: sum, expr: orders.amt}\n  group_by: [order_day]\n",
        resolve_dimension=lambda name, ds=None: "DATE_TRUNC('day', orders.dt)",
    )
    assert "DATE_TRUNC('day', orders.dt)" in sql


def test_bind_substitutes_slots() -> None:
    tmpl = "SELECT x AS m FROM t WHERE 1=1 {extra_filter_clause} GROUP BY x {group_by_append}"
    out = SemanticCompiler.bind(tmpl, extra_filter="dt >= '2026-01-01'", group_by_append=["region"])
    assert "AND dt >= '2026-01-01'" in out
    assert ", region" in out
    assert "{extra_filter_clause}" not in out
    assert "{group_by_append}" not in out


def test_bind_empty_slots() -> None:
    tmpl = "SELECT x AS m FROM t WHERE 1=1 {extra_filter_clause} GROUP BY x {group_by_append}"
    out = SemanticCompiler.bind(tmpl)
    assert "{" not in out
    assert out == "SELECT x AS m FROM t WHERE 1=1 GROUP BY x"


def test_bound_templates_preserve_report_labels_and_filter_values() -> None:
    import duckdb

    marker = "{group_by_append}"
    template = (
        "SELECT label FROM places "
        "WHERE label IN ('New  York', '{group_by_append}') {extra_filter_clause} {group_by_append}"
    )
    with duckdb.connect() as connection:
        connection.execute("CREATE TABLE places(label VARCHAR)")
        connection.executemany("INSERT INTO places VALUES (?)", [("New  York",), ("New York",), (marker,)])
        assert sorted(connection.execute(SemanticCompiler.bind(template)).fetchall()) == [
            ("New  York",),
            (marker,),
        ]
        filtered = SemanticCompiler.bind(template, extra_filter="label = '{group_by_append}'")
        assert connection.execute(filtered).fetchall() == [(marker,)]


async def test_derived_filter_scopes_each_parent_predicate_and_validates_its_table():
    import duckdb
    import pytest

    from flyquery.core.services.semantic.errors import SemanticCompileError

    parent_yaml = (
        "metric:\n  name: revenue\n  type_params:\n"
        "    measure: {name: amount, expr: sales.amount, agg: sum}\n"
        "    filter: sales.early OR sales.late\n"
    )

    async def parent(name):
        return dict(
            name=name,
            definition_yaml=parent_yaml,
            status="PUBLISHED",
            compiled_sql_template=_compile(parent_yaml),
        )

    def derived(predicate):
        return validate_metric_yaml(
            "metric:\n  name: scoped\n  type: derived\n  type_params:\n"
            "    expr: revenue * 2\n    metrics: [{name: revenue}]\n" + f"    filter: {predicate}\n"
        )

    sql = await SemanticCompiler.compile_derived(derived("sales.amount < 10"), parent)
    with duckdb.connect() as db:
        db.execute("CREATE TABLE sales(amount INTEGER, early BOOL, late BOOL)")
        db.execute("INSERT INTO sales VALUES (100, true, false), (4, false, true), (3, true, false)")
        assert db.execute(SemanticCompiler.bind(sql)).fetchone() == (14,)
    with pytest.raises(SemanticCompileError, match="filter"):
        await SemanticCompiler.compile_derived(derived("other.amount < 10"), parent)


async def test_derived_arithmetic_requires_current_acyclic_matching_parents():
    import pytest

    from flyquery.core.services.semantic.errors import SemanticCompileError

    def yaml_derived(name, parent, expression=None, groups=()):
        return (
            f"metric:\n  name: {name}\n  type: derived\n  group_by: {list(groups)}\n  type_params:\n"
            f"    expr: '{expression or parent + ' * 2'}'\n    metrics: [{{name: {parent}}}]\n"
        )

    def stored(name, definition, sql):
        return dict(name=name, definition_yaml=definition, compiled_sql_template=sql, status="PUBLISHED")

    leaf = "metric:\n  name: revenue\n  type_params:\n    measure: {name: amt, agg: sum, expr: sales.amount}"
    parents = {"revenue": stored("revenue", leaf, _compile(leaf))}

    async def read_parent(name):
        return parents.get(name)

    async def compiled(definition):
        return await SemanticCompiler.compile_derived(validate_metric_yaml(definition), read_parent)

    intermediate = yaml_derived("twice", "revenue")
    parents["twice"] = stored("twice", intermediate, await compiled(intermediate))
    assert await compiled(yaml_derived("four_times", "twice"))
    parents["revenue"]["compiled_sql_template"] = _compile(leaf.replace("agg: sum", "agg: max"))
    with pytest.raises(SemanticCompileError, match="dependencies changed"):
        await compiled(yaml_derived("four_times", "twice"))
    with pytest.raises(SemanticCompileError, match="grouping"):
        await compiled(yaml_derived("grouped", "revenue", groups=("region",)))
    with pytest.raises(SemanticCompileError, match="unavailable"):
        await compiled(yaml_derived("unavailable", "unknown"))
    for formula in (
        "COALESCE(revenue, 1)",
        "other + revenue",
        "sales.revenue + 1",
        "42",
        "1; SELECT revenue",
    ):
        with pytest.raises(SemanticCompileError):
            await compiled(yaml_derived("unusable", "revenue", formula))
    parents["twice"] = stored("twice", yaml_derived("twice", "cycle"), "SELECT 1")
    with pytest.raises(SemanticCompileError, match="Cyclic"):
        await compiled(yaml_derived("cycle", "twice"))
