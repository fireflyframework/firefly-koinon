<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->
# Follow a complete workflow

Choose the work you need to complete, then follow its steps through the resulting evidence. Your current organization, workspace roles and credential limits determine the actions available. A role name in this guide does not grant access or make every Settings page available.

| Your task | Start with | Finish by checking |
| --- | --- | --- |
| Read knowledge or ask a dataset question | [Reader and analyst](#read-knowledge-and-inspect-an-answer) | Authorized sources, recorded values and the answer's audit. |
| Import, update or curate knowledge | [Knowledge editor](#import-and-maintain-knowledge) | Processing, current availability and retained original versions. |
| Keep a cloud folder up to date in the Library | [Synchronize a Google Drive or SharePoint folder](#synchronize-a-google-drive-or-sharepoint-folder) | Next check, run history, and the outcome for each file. |
| Configure people, models and communications | [Organization administrator](#administer-an-organization) | Saved configuration and the operation it enables, using an end-user account too. |
| Install or change protected infrastructure | [Deployment operator](#operate-the-installation) | Migrations, grants, storage, workers and a representative functional exercise. |
| Connect an application or external agent | [Integration owner](#connect-an-application) | Its own authenticated read, permitted mutation and revocation checks. |

## Read knowledge and inspect an answer

1. Sign in to the intended installation. Open **Library** and choose a space you can access. Projects and folders organize that space and currently inherit its permissions; a project name does not establish a separate access policy. Private chat projects have a different purpose. Start with [Library](library.md).
2. Open a document or dataset and inspect its availability. A listed resource can still be processing, unavailable or awaiting an index. For a dataset, inspect the registered tables and schema before asking about a column. A filename is not its SQL table name.
3. Open **Chat**, choose the intended knowledge scope and ask a bounded question. For a first check, use the [fictional acceptance sources](knowledge-setup.md#complete-the-first-acceptance-exercise), whose answers you know independently. A dataset question also needs current query authority.
4. Open **Audit** on the completed reply. Inspect the selected document passage or dataset snapshot, tool outcomes and executed SQL where relevant. Follow the citation to its recorded source. A successful stream or plausible sentence is not enough; [Agents and chat](agents.md) explains the output evidence.
5. Ask a question that the sources cannot answer. Expect an insufficient-evidence response rather than a general-knowledge substitute. If a stream disconnects, reconnect to the retained operation instead of starting another generation merely to recover its display.
6. Use [versions and lineage](lineage.md) to distinguish the source used by an older answer from today's version. If you need an export or authenticated share, follow the separate [review and confirmation workflow](exports-sharing.md). A share grants no access to its sources, and private-derived answers have additional restrictions.

Keep personal conversation memory and private attachments separate from shared knowledge. Enabling memory for your chat project does not share another conversation or its files. Read [conversation memory](conversation-memory.md) before approving remembered context in a share or publication.

## Import and maintain knowledge

1. Confirm the destination space, project, folder and current write authority. Choose **document** for passage retrieval or **dataset** for table processing. Review [formats and effective limits](intake-formats.md) before selecting files.
2. Use **Add knowledge**, inspect the intake review and submit once. For durable intake, retain the batch identity and its current state. Acceptance of an upload or batch does not mean processing or indexing has finished.
3. Inspect the resource's processing and availability. If the original was stored but its outcome could not be confirmed, open **Library**, **Uploads** and inspect that same batch. Signing in or reopening the panel does not submit it again. Follow [bulk intake](bulk-intake.md) and [same-original recovery](../operations/durable-bulk.md) before deciding on an offered action.
4. Verify the original version, extracted parts or tables, and an independently known answer. Test a reader outside the source's space as well: the excluded source must not appear in their results.
5. Make a supported metadata edit, move, archive or versioned replacement using the current revision. Reload after a conflict and review the new state. Protected installation roots cannot be moved or archived. A folder move does not grant a new person access. See [Library maintenance](library.md#maintain-and-inspect) and [source history](lineage.md).
6. After replacing content, ask again. Check that the new answer uses the replacement while the older answer retains its immutable evidence. Preserve failed or partial intake records; an uncertain original is not a reason to upload it again.
7. To curate one completed assistant reply, choose **Save as knowledge**. Edit the title and body, select a permitted destination and request **Review proposal**. Inspect the server's before/after content and evidence, then make the separate confirmation. **Draft** is the default. Publishing requires its own explicit decision, and remembered context requires the separate unchecked consent. [The curation walkthrough](agents.md#save-a-reviewed-answer-as-knowledge) covers conflicts and pending outcomes.

![Retained uploads with an explicitly selected batch](../assets/screenshots/retained-uploads-1440.png)

This is controlled example data from the [recorded screenshot provenance](../assets/screenshots/retained-uploads.provenance.json). It illustrates the workflow, not a live deployment's recovery result.

## Synchronize a Google Drive or SharePoint folder

Choose one source folder in Google Drive or SharePoint and one destination folder in the Koinon Library. A single synchronization can import both documents and tables. For example, put a PDF report and an Excel budget in the selected source folder and include both formats. Koinon imports a copy of each into the destination and leaves the originals in place.

Your operator must enable content sources and synchronization, configure the provider, and run the worker. Both features default to off. If **Synchronization** is missing from **Library**, ask your operator whether content sources are enabled. When **New synchronization** is disabled, you can still open existing synchronizations. If the page reports that folder synchronization is unavailable, ask the operator to check the installation settings.

A folder that includes both **Documents** and **Tables** needs two model assignments in the destination workspace. During review, Koinon identifies which processing setup is missing. If you can manage settings, choose **Open model assignments**, select the destination workspace and configure the indicated models. Otherwise, ask an administrator to configure them for that workspace. Return to the folder review and choose **Try again** before starting the sync. [Model assignment setup](knowledge-setup.md#5-assign-processing-models-and-choose-rag-or-rlm)

1. In **Library**, open **Synchronization**. Open **Connected sources**, choose **Connect account** for the provider and complete sign-in with an account that can read the folder. If authorization times out, check the account in **Connected sources**. If it shows **Connected**, continue. Otherwise, choose **Connect account** for the same provider and complete the new sign-in. Return to **Synchronization** and choose **New synchronization**.
2. Under **Choose content**, choose the **Connected account**. For Google Drive, open the drive and browse to the folder. For SharePoint, use **Find a SharePoint site**, open the site and its document library, then browse to the folder. Choose **Use this folder**. Turn on **Include subfolders** to include descendants. Use **Exclude** for individual files or folders you want to leave out.
3. Under **File formats**, select the formats to import from this folder. The label beside each format tells you how Koinon processes it. **Documents** extracts passages from PDF, Word DOCX, and PowerPoint PPTX files. **Tables** imports Excel XLSX and CSV data for queries. On Google Drive, selecting DOCX includes Google Docs, PPTX includes Slides, and XLSX includes Sheets. The available formats depend on your installation.
4. Under **Structure**, select the writable **Destination folder** in Koinon. For example, select the whole `Client A` folder, include its subfolders, and select `Engagement` as the destination. **Keep folder structure** imports files from `Client A/Reports` and `Client A/Budgets` into `Engagement/Reports` and `Engagement/Budgets`. **Put files in one folder** imports the selected files directly into `Engagement`. If two files resolve to the same path, change the selection or structure and review again. Your operator manages the storage bucket separately.
5. Under **Updates**, choose **Only when I start a sync**, **Every…** for an interval in minutes, or **Daily** or **Weekly** for a local time and time zone. Weekly also takes weekdays. This sets when the worker checks for changes. Processing and indexing can finish later. Under **When a file leaves the selection**, choose **Pause for review** or **Retire its imported copy**.
6. Choose **Review synchronization**. If preparation is still running, use **Check status**, then **Review prepared selection** when available. Inspect the destination paths, formats, exclusions, conflicts, and **Next scheduled check**. Resolve any blocking conflicts and choose **Approve and start sync**. If the rules were approved and the page offers **Start sync**, use it to start the first run. If processing is temporarily unavailable, leave the review open and choose **Try again** when the worker is available. This refreshes the review. Starting the synchronization still requires your approval.

### Change how an existing folder processes files

If an existing synchronization handles only documents or only tables, you can review how it will handle both. The review keeps the same source folder, Library destination, and run history.

1. Open **View synchronization**. Pause the synchronization and wait for any active run to finish.
2. Choose **Review file processing**. Select the file types to include and review how Koinon will process each one. Check the existing destination and the update schedule.
3. Choose **Review synchronization**, then **Verify existing imports**. Koinon finds the files already imported from this folder and checks whether the proposed settings can use them. Choose **Check verification** to refresh the progress.
4. To inspect individual files, expand **Verification by file** and choose **Show file status**. Use **Next page of files** to see more. **File details unavailable** means Koinon could not confirm your access to that file.
5. When verification is ready, choose **Review prepared selection**. Check the proposed settings and choose **Apply changes and keep paused**. You can leave the folder paused while you review earlier runs.
6. When you are ready, choose **Resume synchronization**. For a manual schedule, choose **Sync now** to start the next check. Open **Run history** to see what happened to each file.

If the connection drops, reload the same tab while signed in to the same session. If **Retry verification request** appears, choose it to recover the original request. If verification has expired, choose **Prepare folder again** and follow the action offered for the new preparation. To stop a verification already in progress, choose **Cancel verification** and confirm. The folder stays paused.

For example, suppose the folder already contains a workbook that Koinon imported. If the workbook is unchanged at the first check after you resume, Koinon keeps its existing tables. If someone has updated values in the same worksheets, the check can publish the new values to those tables. In **Run history**, open that run and expand **Published file version** for the workbook to see which source version was published.

If Koinon reports that earlier imports could not be verified, keep the folder paused and ask your administrator to check the affected imports.

### Follow later changes and recover a file

The first run checks the contents of your selected folder against its rules. Later runs pick up changes from the last completed check. If the provider’s saved position expires, Koinon checks the selection again, which can take longer. For example, if a colleague adds a PDF to an included subfolder and updates a selected workbook, the next check can import the PDF and update the existing tables. Both files belong to the same synchronization. If Koinon detects a local edit or needs to match changed workbook tables to existing ones, it keeps the previous content for review. To change the selection, schedule, or handling of removals, open **View synchronization**, then **Edit rules** and review the new settings.

Open **View synchronization** to see where the folder stands.

- **Next scheduled check** tells you when Koinon plans to check the source. To request a check now, choose **Sync now**.
- **Last complete source check** tells you when Koinon last finished checking the selected source. While the next run is checking or processing files, this still shows the previous completed check.
- **Last successful synchronization** shows the last run that finished successfully and whether it found changes. **No changes found** means the check completed and there was nothing new to publish.

Under **Run history**, choose **View run** to follow the current run or inspect an earlier one. **Run status** shows its progress. **Status last checked** tells you when the screen last refreshed. Locate the file by its relative path. A run marked **Completed with issues** can include successful files. Each row shows its own status and, when available, its processing type, format, and last update. If the only issue is a file with an unsupported format, later checks can still pick up new supported files in the folder.

When a replacement is processing, **Last published** shows when Koinon last published a copy of that file. Expand **Published file version** to see which provider revision it was. **Published version available in search** means that copy can still be found while the replacement is being processed. **Published version unavailable in search** means Koinon has a publication record but cannot currently confirm that it can serve the copy in search.

| What you see | What to do |
| --- | --- |
| **Processing** or **Synchronized** | Check again for **Searchable** before using the file in an answer. Readers also need Koinon access and a source account that can verify their current access to the original. |
| **Skipped** or **Needs attention** | Read the reason. Check the selected format, source access, or conflicting destination. For a workbook that needs table matching, use **Review tables** to match existing tables, add new ones, and confirm any removals before approving. |
| **Failed** or **Reconnect required** | Inspect the affected items. For an account issue, open **Connected sources** and **Reconnect account** with the same provider account. Use **Retry eligible items** when the run offers it. |
| **Checking the result**, or a request whose outcome is unknown | Reopen the same run and use **Check status**, or **Check request** for an uncertain command, before starting another import. |

To stop future checks, use **Pause synchronization**. Work already accepted may finish. **Cancel run** stops the selected run and keeps completed copies. **Retire synchronization** makes its imported copies unavailable and retains the internal history.

## Administer an organization

1. Confirm current organization-wide administrator membership. Use the current organization; if several organizations are available, choose the intended one before opening your avatar menu and **Settings**. A workspace administrator does not automatically receive organization-wide Settings access. Use [the setting map](administration.md#find-a-setting) when locating a control.
2. Review **Access**, people and identity separately. Names, departments and email addresses do not grant membership. Use the supported invitation or membership workflow; do not change an identity-provider subject to repair access. [People and organization](people-and-organization.md) explains these boundaries.
3. For a new organization, follow [guided configuration](knowledge-setup.md). For an existing one, use [the configuration lifecycle](configuration-lifecycle.md): capture the current provider, role assignments and active targets before changing them.
4. Verify the organization's chat default and a small source-backed answer. Creating an agent alone does not select it for everyone. Check a permitted reader and a denied source, then inspect source and execution evidence.
5. Open **Communications** to review the operator-verified sender, permitted channels, administrator schedules and delivery history. Before expecting email, establish recipient eligibility. An administrator can use an [operator-approved delivery contact](../reference/operator-delivery-contacts.md) without enabling directory synchronization; invitations and ordinary recipient lanes keep their own directory requirements. A welcome-only contact is not recurring-summary authorization.
6. Preview the actual HTML and plain-text email and review the next scheduled time. Saving a policy or previewing a message does not send it or establish delivery. Record provider acceptance and confirmed mailbox arrival separately. See [communications](../operations/communications.md).
7. Use **Platform health**, processing outcomes and audit to investigate missing prerequisites. Unknown or expired observations are not successful checks. Recheck authority after a role change and verify that a revoked application can no longer read the affected content.

## Operate the installation

1. Complete [first start](../operations/first-start.md) with the reviewed database roles, migrations, encryption keys, identity configuration and public origin. A successful external sign-in does not by itself create product membership.
2. Verify persistent final storage and independent bulk staging, then start the appropriate [worker role and consumers](../operations/workers.md). API readiness alone does not consume queued work.
3. Establish the first administrators through the native audited initialization workflow. For ongoing administrator email, follow [operator delivery contacts](../reference/operator-delivery-contacts.md) with a separate approved operator role. This is not a way to create users or grant membership.
4. Hand organization configuration to its administrator and complete the document/dataset acceptance exercise together. Record the release, original identities, current permissions, active indexes and observed outcomes.
5. Before upgrading, test the released migrations and scoped grants against an isolated restored copy. Preserve previous image and configuration references, and use [backup and restore](../operations/backup-restore.md). A code rollback requires compatibility with the resulting schema; it is not permission to downgrade retained data.

## Connect an application

Start with the complete [Python](headless-python.md), [TypeScript](headless-typescript.md) or [Java 21+](headless-java.md) walkthrough. Keep its authentication setup, imports, request types and error handling together. Use the [permission guide](api-permissions.md) to select the required scopes and resource limits; a credential cannot exceed its owner's current access.

For MCP, follow the appropriate [client connection guide](integrations.md) and [external-agent operations](external-agent-management.md). Use the deployment's actual endpoint and registered authentication configuration. Package validation does not establish that a hosted client completed authorization, renders review UI or supports every management action. Publishing proposed knowledge still needs explicit human review in a supported flow.

Test an authenticated read, a permitted revision-checked mutation and a denied operation. For an unknown write outcome, inspect the retained operation before any explicit replay decision. Finally revoke the connection and verify the next protected operation fails. Record this client acceptance separately from source, SDK, package and deployment checks.

## Keep an acceptance record

Use fictional inputs until this path works. Record what was actually checked; leave unavailable evidence explicit.

| Record | Include |
| --- | --- |
| Configuration | Release, organization/workspace, selected model roles and relevant revisions; no credentials. |
| Knowledge | Original/version IDs, processing outcome, active index and the independently expected result. |
| Authorization | Allowed actor and scope, excluded source, and the outcome after revocation. |
| Answer | Exact source or dataset snapshot, output audit and completed-stream reconnect outcome. |
| Communication | Recipient eligibility, preview language/sender, outbox status, provider acceptance and separately confirmed receipt. |
| Recovery | The same retained operation and original bytes, the reviewed decision and the observed result. |

Local tests and controlled screenshots document implementation behavior. They do not fill in untested provider, recipient, external-client or deployment outcomes.
