# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Render standalone TypeScript contracts from the shared Python SDK wire schemas."""
import argparse
import importlib
import inspect
import json
import sys
from pathlib import Path

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import models_json_schema

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'sdk/python/src'))

# Preserve the existing required response fields exported by types.ts.
ALIASES = {name: 'BatchQuery' + name for name in ('AgentUsage', 'UsageSummary', 'ClarificationFrame')}
ALIASES['CatalogEntry'] = 'BrowseCatalogEntry'
ALIASES['CatalogSummary'] = 'BrowseCatalogSummary'
ALIASES['KnowledgeScope'] = 'BrowseKnowledgeScope'
ALIASES['DeliveryStatus'] = 'RecoveryDeliveryStatus'


def kind(schema):
    if '$ref' in schema:
        name=schema['$ref'].split('/')[-1]
        return 'Json' if name=='JsonValue' else ALIASES.get(name,name)
    if 'const' in schema:return json.dumps(schema['const'])
    if 'enum' in schema:return ' | '.join(json.dumps(value) for value in schema['enum'])
    variants=schema.get('anyOf',schema.get('oneOf'))
    if variants:return ' | '.join(kind(value) for value in variants)
    selected=schema.get('type')
    if selected=='null':return 'null'
    if selected=='string':return 'string'
    if selected in ('integer','number'):return 'number'
    if selected=='boolean':return 'boolean'
    if selected=='array':return 'Array<'+kind(schema.get('items',{}))+'>'
    if selected=='object':
        additional=schema.get('additionalProperties')
        return 'Record<string,'+(kind(additional) if isinstance(additional,dict) else 'Json')+'>'
    return 'Json'


def render():
    modules = (
        'folder_upgrades', 'folder_sources', 'recorded_evidence', 'source_validation', 'source_mapping',
        'source_sync', 'source_sync_pages', 'reader_sources', 'document_reads',
        'provenance_reads', 'catalog_browse', 'history_browse', 'content_sources',
        'communications_recovery', 'platform_health', 'availability', 'activity',
        'memory', 'bulk_queries', 'bulk', 'corporate_profiles',
        'organization_people', 'document_history', 'mcp_applications', 'mcp',
        'external_reviews', 'external_file_reviews', 'organization_branding', 'organization_knowledge',
        'mode_transitions', 'organization_chat', 'authorized_applications', 'indexes',
        'identity', 'attachments', 'evidence', 'exports',
        'sharing', 'proposals', 'glossary', 'answer_audit',
        'provenance', 'coordinates', 'curated', 'dataset_files',
    )
    classes = []
    for name in modules:
        module = importlib.import_module('koinon_sdk.' + name)
        # Pydantic can cache specialized generic base classes in the module under
        # synthetic names. Only named SDK declarations belong in the public API.
        classes.extend(
            model for symbol, model in vars(module).items()
            if symbol.isidentifier() and inspect.isclass(model)
            and issubclass(model, BaseModel) and model.__module__ == module.__name__
        )
    from koinon_sdk.models import AttachmentHistorySummary
    classes.append(AttachmentHistorySummary)
    _,schemas=models_json_schema([(value,'validation') for value in classes],ref_template='#/$defs/{model}')
    from koinon_sdk import folder_sources
    for name in ('FolderOperationReceipt', 'VersionedMappingOutput'):
        schema = TypeAdapter(getattr(folder_sources, name)).json_schema(ref_template='#/$defs/{model}')
        schemas['$defs'].update(schema.pop('$defs', {}))
        schemas['$defs'][name] = schema
    lines=['// Copyright 2026 Firefly Software Foundation','// SPDX-License-Identifier: Apache-2.0','// Generated from source-backed standalone SDK wire schemas.',"import type {Json} from './types.js';",'']
    for name,schema in sorted(schemas['$defs'].items()):
        name=ALIASES.get(name,name)
        properties=schema.get('properties')
        if properties is None:
            lines.append('export type '+name+' = '+kind(schema)+';')
            continue
        required=set(schema.get('required',[]))
        if name in {'FolderMappingOutput', 'LegacyMappingOutput', 'FolderMappingSummary', 'LegacyMappingSummary'}:
            # The server always serializes these response discriminants, including their defaults.
            required.add('schema_version')
        if not properties and schema.get('additionalProperties') is False:
            lines.append('export type '+name+' = Record<string,never>;')
            continue
        lines.append('export interface '+name+' {')
        for field,value in properties.items():
            lines.append(' '+json.dumps(field)+('' if field in required else '?')+': '+kind(value)+';')
        lines.append('}')
    lines.extend(['export type AttachmentStatus = AttachmentView["status"];','export type AttachmentKind = AttachmentView["kind"];',''])
    return '\n'.join(lines)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    target=ROOT/'sdk/typescript/src/generated.ts'
    content=render()
    if args.check:
        assert target.exists() and target.read_text()==content,'Generated TypeScript contracts are stale'
    else:target.write_text(content)


if __name__=='__main__':main()
