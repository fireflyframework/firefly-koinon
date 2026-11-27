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

"""SemanticCompiler: ``MetricDefinition`` -> DuckDB SQL template (+ runtime bind).

Compilation is deterministic: the same definition always produces the same
template. The template carries two runtime substitution slots that
:meth:`SemanticCompiler.bind` fills at query time:

* ``{extra_filter_clause}`` -- an extra ``AND <predicate>`` appended to WHERE
* ``{group_by_append}``     -- extra ``, <column>`` entries appended to GROUP BY

Table resolution: a measure ``expr`` may be a qualified ``table.column`` (the
table is taken from the prefix) or a bare column, in which case an injected
``resolve_table(column, dataset_id)`` callback resolves the owning table from
the schema knowledge base. ``group_by`` entries that name a published
dimension are resolved via ``resolve_dimension(name, dataset_id)``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from sqlglot import Dialect, TokenType, exp, parse, parse_one
from sqlglot.errors import ParseError

from flyquery.core.services.semantic.errors import SemanticCompileError
from flyquery.core.services.semantic.yaml_schema import MeasureSpec, MetricDefinition, validate_metric_yaml

EXTRA_FILTER_SLOT = "{extra_filter_clause}"
GROUP_BY_SLOT = "{group_by_append}"
_MAX_DERIVED_SQL_BYTES = 256 * 1024

ResolveTable = Callable[..., str]
ResolveDimension = Callable[..., str]


def _table_of(expr: str, resolve_table: ResolveTable | None, dataset_id: object) -> str:
    """Resolve the base table for a measure expression."""
    if "." in expr:
        return expr.split(".")[0]
    if resolve_table is not None:
        return resolve_table(expr, dataset_id)
    return expr


def _agg_sql(measure: MeasureSpec) -> str:
    """Render an aggregate expression (``COUNT(DISTINCT ...)`` for count_distinct)."""
    column = measure.expr or measure.name
    if measure.agg == "count_distinct":
        return f"COUNT(DISTINCT {column})"
    return f"{measure.agg.upper()}({column})"


def _derived_formula(metric: MetricDefinition, names: list[str]) -> str:
    """Admit arithmetic over exactly the declared operands and bind names by position."""
    if not names or len(names) > 64 or len({name.casefold() for name in names}) != len(names):
        raise SemanticCompileError("Supply one to 64 distinct metric references")
    try:
        statements = parse(metric.type_params.expr or "", read="duckdb")
    except ParseError as error:
        raise SemanticCompileError("Invalid derived metric arithmetic") from error
    if len(statements) != 1 or statements[0] is None:
        raise SemanticCompileError("Supply one derived metric expression")
    formula = statements[0]
    found = set()
    for node in formula.walk():
        if isinstance(node, exp.Column):
            if node.table or node.name not in names:
                raise SemanticCompileError("Derived expression refers to an undeclared metric")
            found.add(node.name)
        elif not (
            isinstance(
                node, (exp.Identifier, exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Mod, exp.Neg, exp.Paren)
            )
            or isinstance(node, exp.Literal)
            and node.is_number
        ):
            raise SemanticCompileError("Derived expressions support numeric arithmetic over metric names")
    if found != set(names):
        raise SemanticCompileError("Every declared metric must occur in the expression")
    positions = {name: index for index, name in enumerate(names)}
    return formula.transform(
        lambda node: (
            exp.Max(this=exp.column(f"metric_{positions[node.name]}"))
            if isinstance(node, exp.Column)
            else node
        )
    ).sql(dialect="duckdb", comments=False)


def _filter_parent(template: str, predicate: str) -> str:
    """Conjoin a validated filter at each leaf without modifying SQL literals or grouping slots."""
    from flyquery.core.services.semantic.firewall import assert_safe_template

    wrapped = f"SELECT 1 WHERE ({predicate})"
    assert_safe_template(wrapped)
    condition = parse_one(wrapped, read="duckdb")
    if any(
        condition.args.get(key)
        for key in ("group", "having", "order", "limit", "offset", "qualify", "from_", "joins")
    ):
        raise SemanticCompileError("Derived filter must be one predicate")
    where = condition.args["where"].this
    if not isinstance(where, exp.Paren):
        raise SemanticCompileError("Derived filter must be one predicate")
    references = {col.table.casefold() for col in where.find_all(exp.Column)}
    tree = parse_one(SemanticCompiler.bind(template), read="duckdb")
    for select in tree.find_all(exp.Select):
        source = select.args.get("from_")
        if source and isinstance(source.this, exp.Table) and references - {source.this.name.casefold()}:
            raise SemanticCompileError("Derived filter must reference a table present in every parent")

    # Generated aggregate leaves each have one WHERE followed by their filter slot.
    # Token offsets keep identical marker text in literals or identifiers untouched.
    chunks = []
    cursor = 0
    where_end = None
    for token in Dialect.get_or_raise("duckdb").tokenize(template):
        if token.token_type == TokenType.WHERE:
            where_end = token.end + 1
        elif token.token_type == TokenType.L_BRACE and template.startswith(EXTRA_FILTER_SLOT, token.start):
            if where_end is None:
                raise SemanticCompileError("Parent metric has an invalid filter slot")
            chunks.extend(
                (
                    template[cursor:where_end],
                    " (",
                    template[where_end : token.start].strip(),
                    ") AND ",
                    where.sql(dialect="duckdb", comments=False),
                    " ",
                )
            )
            cursor = token.start
            where_end = None
    if not chunks:
        raise SemanticCompileError("Parent metric has no filter slot")
    return "".join((*chunks, template[cursor:]))


class SemanticCompiler:
    """Compiles a validated :class:`MetricDefinition` to a DuckDB SQL template."""

    @staticmethod
    def compile(  # noqa: A003 - matches the documented public name
        metric: MetricDefinition,
        *,
        resolve_table: ResolveTable | None = None,
        resolve_dimension: ResolveDimension | None = None,
        dataset_id: object = None,
    ) -> str:
        """Compile a metric definition to a DuckDB SELECT template with runtime slots."""
        group_by = [
            (resolve_dimension(col, dataset_id) if (resolve_dimension and "." not in col) else col)
            for col in metric.group_by
        ]

        if metric.type in ("simple", "cumulative"):
            measure = metric.type_params.measure
            if measure is None:
                raise SemanticCompileError("Supply the metric measure")
            table = _table_of(measure.expr or measure.name, resolve_table, dataset_id)
            if metric.type == "cumulative":
                tp = metric.type_params
                bucket = f"DATE_TRUNC('{tp.grain}', {tp.time_column})"
                select = f"{bucket} AS bucket, {_agg_sql(measure)} AS {metric.name}"
                return (
                    f"SELECT {select} FROM {table} WHERE 1=1 {EXTRA_FILTER_SLOT} "
                    f"GROUP BY {bucket} {GROUP_BY_SLOT} ORDER BY bucket"
                )
            select_parts = [*group_by, f"{_agg_sql(measure)} AS {metric.name}"]
            where = metric.type_params.filter
            where_sql = f"{where} {EXTRA_FILTER_SLOT}" if where else f"1=1 {EXTRA_FILTER_SLOT}"
            sql = f"SELECT {', '.join(select_parts)} FROM {table} WHERE {where_sql}"
            sql += f" GROUP BY {', '.join(group_by)} {GROUP_BY_SLOT}" if group_by else f" {GROUP_BY_SLOT}"
            return sql

        if metric.type == "ratio":
            num = metric.type_params.numerator
            den = metric.type_params.denominator
            if num is None or den is None:
                raise SemanticCompileError("Supply both ratio measures")
            table = _table_of(num.expr or num.name, resolve_table, dataset_id)
            ratio = f"CAST({_agg_sql(num)} AS DOUBLE) / NULLIF({_agg_sql(den)}, 0)"
            select_parts = [*group_by, f"{ratio} AS {metric.name}"]
            sql = f"SELECT {', '.join(select_parts)} FROM {table} WHERE 1=1 {EXTRA_FILTER_SLOT}"
            sql += f" GROUP BY {', '.join(group_by)} {GROUP_BY_SLOT}" if group_by else f" {GROUP_BY_SLOT}"
            return sql

        raise SemanticCompileError("Derived metrics require their published parent definitions")

    @staticmethod
    async def compile_derived(
        metric: MetricDefinition,
        read_parent: Callable[[str], Awaitable[Mapping[str, Any] | None]],
    ) -> str:
        """Compile arithmetic from published aggregates in the caller's authorized scope."""
        from flyquery.core.services.semantic.firewall import assert_safe_template

        cache: dict[str, tuple[MetricDefinition, str]] = {}

        async def build(current: MetricDefinition, path: tuple[str, ...]) -> str:
            names = [ref.name for ref in current.type_params.metrics]
            formula = _derived_formula(current, names)
            inputs = []
            keys = [f"key_{i}" for i in range(len(current.group_by))]
            size = 0
            for index, name in enumerate(names):
                if name.casefold() in path or len(path) > 32:
                    raise SemanticCompileError("Cyclic or excessively deep metric dependency")
                if name not in cache:
                    if len(cache) + len(path) > 500:
                        raise SemanticCompileError("Derived metric has too many dependencies")
                    row = await read_parent(name)
                    if not row or row.get("status") != "PUBLISHED" or not row.get("compiled_sql_template"):
                        raise SemanticCompileError("A published parent metric is unavailable")
                    parent = validate_metric_yaml(row["definition_yaml"])
                    if row["name"] != name or parent.name != name:
                        raise SemanticCompileError("Published parent name differs from its definition")
                    template = row["compiled_sql_template"]
                    if parent.type == "derived":
                        rebuilt = await build(parent, (*path, name.casefold()))
                        if rebuilt != template:
                            raise SemanticCompileError("Published parent dependencies changed")
                    else:
                        assert_safe_template(template)
                    cache[name] = parent, template
                parent, template = cache[name]
                if parent.group_by != current.group_by or parent.type == "cumulative":
                    raise SemanticCompileError("Parent metric grouping must match the derived metric")
                # Applying a derived filter at each leaf preserves each parent's own filters.
                if current.type_params.filter:
                    template = _filter_parent(template, current.type_params.filter)
                size += len(template.encode())
                if size > _MAX_DERIVED_SQL_BYTES:
                    raise SemanticCompileError("Expanded derived metric exceeds 256 KiB")
                aliases = [*keys, f"metric_{index}"]
                inputs.append(f"SELECT * FROM ({template}) AS operand({', '.join(aliases)})")
            columns = [
                f"{key} AS {exp.to_identifier(name.rsplit('.', 1)[-1], quoted=True).sql()}"
                for key, name in zip(keys, current.group_by, strict=True)
            ]
            columns.append(f"{formula} AS {exp.to_identifier(current.name, quoted=True).sql()}")
            union = " UNION ALL BY NAME ".join(inputs)
            group = " GROUP BY " + ", ".join(keys) if keys else ""
            compiled = f"SELECT {', '.join(columns)} FROM ({union}) AS operands{group}"
            if len(compiled.encode()) > _MAX_DERIVED_SQL_BYTES:
                raise SemanticCompileError("Expanded derived metric exceeds 256 KiB")
            return compiled

        return await build(metric, (metric.name.casefold(),))

    @staticmethod
    def bind(
        template: str,
        *,
        extra_filter: str | None = None,
        group_by_append: list[str] | None = None,
    ) -> str:
        """Bind SQL slots while preserving quoted values, identifiers and comments."""
        replacements = {
            EXTRA_FILTER_SLOT: f"AND {extra_filter}" if extra_filter else "",
            GROUP_BY_SLOT: ", " + ", ".join(group_by_append) if group_by_append else "",
        }
        pieces = []
        cursor = 0
        for token in Dialect.get_or_raise("duckdb").tokenize(template):
            if token.token_type != TokenType.L_BRACE:
                continue
            for marker, replacement in replacements.items():
                if template.startswith(marker, token.start):
                    end = token.start
                    if not replacement and end > cursor and template[end - 1] == " ":
                        end -= 1
                    pieces.extend((template[cursor:end], replacement))
                    cursor = token.start + len(marker)
                    break
        pieces.append(template[cursor:])
        return "".join(pieces).strip()


# Back-compat alias for existing imports.
MetricFlowCompiler = SemanticCompiler
