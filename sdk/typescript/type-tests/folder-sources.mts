// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import type {VersionedMappingOutput, VersionedMappingValidationInput, FolderCapabilitiesOutput} from '../src/generated.js';
import type {ContentSourcesApi} from '../src/content-sources.js';

declare const mapping: VersionedMappingOutput;
if (mapping.schema_version === 2) {
 const route: 'document' | 'dataset' = mapping.policy.processing_policy.routes[0]!.mode;
 void route;
 // @ts-expect-error Folder policies have per-file routes, never a whole-sync mode.
 mapping.policy.mode;
} else {
 const mode: 'document' | 'dataset' | undefined = mapping.policy.mode;
 void mode;
}
declare const input: VersionedMappingValidationInput;
// @ts-expect-error The wire input is a flat union, not a RootModel envelope.
input.root;
declare const capability: FolderCapabilitiesOutput;
const enabled: boolean | undefined = capability.folder_creation_available;
void enabled;
declare const api: ContentSourcesApi;
const current: Promise<VersionedMappingOutput> = api.folderMapping('tenant', 'mapping');
void current;
