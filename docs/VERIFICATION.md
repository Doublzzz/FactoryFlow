# Verification scope / 验证范围

## Current source / 本次源码 — 2026-12-12

The source workflow builds the web app, runs backend tests on PostgreSQL 18, checks contracts and architecture, runs UI logic tests, verifies the separate MCP package and exercises a real local stdio relay. Look up the exact commit in [Actions](https://github.com/Doublzzz/FactoryFlow/actions). A skipped test is outside that run’s evidence.

- [Reply tests](../apps/api/tests/test_statement_reply.py) cover an unsaved quote with no business effects, explicit line choice, pricing and tax, a registered reply, stale evidence, idempotent retries, rollback and concurrent changes. An actual second signature is selected separately.
- [Morning briefing](../apps/mcp/tests/test_daily_briefing.py) and [open balances](../apps/api/tests/test_receivables.py) cover shared stock, missing facts, customer and currency separation, receipts against formal statements, reversals and unspecified due dates.
- [Browser logic](../scripts/test-statement-reply.mjs) checks source selection, explicit confirmation and obsolete proposals. Rendered UI testing requires a separate browser run. The receivables browser smoke test needs a preinstalled Playwright package and Chrome. Native Windows packaging checks require explicit inputs.
- A local synthetic upgrade and a separate backup restore from the published `0018_purchase_documents` source to `0022_receivables` retained the original export bytes, old response fields, audit and command results. The test settlement stayed at CNY 600.00 with no payment or due date inferred.

合成演练中，48 行账单有 1 行少认 10 件。试算与页面核对金额一致。未说明送货行时先等人选择。另验了更新回信后拒绝过时确认、提交成功但响应丢失时原样重试、第二次回签另选证据。详见[流程和复算数据](WORKFLOWS.md)。

These checks concern synthetic data on a development machine. A browser at phone width does not verify a phone client. No new Windows download, live upgrade, real-customer acceptance, human time saving or commercial outcome is asserted.


## Portable, intake and text-check development evidence — 2026-11-17

These results belong to the matching development implementation in isolated synthetic environments, not a newly executed full run of this checkout or acceptance of a public binary:

- Portable build: 125 focused/architecture tests passed, 1 conditional PostgreSQL-input test skipped. Actual bundled Python, PostgreSQL and OCR passed blank setup, order/delivery/formal Excel, restart and independent restore from a new path containing Chinese characters/spaces. Seven MCP queries and restore/reconfiguration passed; 44 business-table digests were unchanged during reads, excluding normal sessions/login audit. Restricted-PATH checks passed on the prepared machine; second physical-machine acceptance remains pending.
- Original intake: 172 MCP tests passed. Actual HTTP/stdio, local OCR and original-byte download passed. WorkBuddy and Doubao desktop attachments returned pending candidates. WorkBuddy's WeChat mini-program and Doubao phone-to-computer Work task both submitted the same synthetic PDF; byte-identical download and tool receipts confirmed reuse of the same source/recognition records. Formal orders remained zero. Recognition can include unwanted page text, so human comparison is required. Later packaging/launcher checks passed 74 tests with 1 conditional skip.
- Text checks: a broader backend/architecture run passed 1,356 tests with 1 skip before the final punctuation correction; final focused coverage passed 97, and the then-current MCP suite passed 126. Contract drift, frontend typecheck/build and translation checks passed. FF, Doubao Work and WorkBuddy actually read the same selected-reply digest. Model/client answers included mistakes and were corrected; access and shared facts do not establish reliable automatic business judgment. Queries left 44 business tables unchanged except normal session/login audit; later human actions changed only the expected records through existing forms.

The page's selected text and related facts are sent to its configured provider only when the person requests a check. Attachments are not read. Reply selection, quoted evidence, versions, units and payment uncertainty remain human review boundaries. The two external clients do not inherit the page's structured-output and citation validation. No new schema or ledger command is introduced by these additions.

本节是匹配开发实现的有界证据，不冒称本仓库本轮全量重跑。手机两条路线同文件去重、三端同事实与人工承接分别核验；真实工厂材料、第二台物理机、新便携公开包、Windows 10 实机和实体打印仍待验收。旧 preview.3 二进制保持，以下旧版本记录不覆盖这些新能力。

## MCP source update / MCP 源码更新 — 2026-11-09

The matching development implementation passed **112 MCP tests** and **14 targeted real PostgreSQL tests** after the final query corrections. Its broader backend run completed **1,280 passed / 1 skipped** before the last Unicode SQL correction; the 14-test targeted rerun covers that correction. These development results are not relabeled as a full run of this public checkout. The source workflow now separately installs and tests the optional MCP package; current repository CI is shown in Actions.

Real HTTP/stdio tests in a new synthetic environment covered six default read tools, eight opt-in tools, a discarded confirmation response followed by process restart, a real committed HTTP response deliberately lost, and an unsent preview that remains unknown. Final-source readback recovered both original confirmations. Eight successful reads plus a missing-order error check left all 44 business tables unchanged, excluding normal sessions and identity-login audit. Across the full synthetic trial, only the expected three orders/six lines and corresponding revisions, receipts, order events and audit rows were added; inventory, fulfillment and statements were unchanged. Test services were stopped.

本地匹配实现：MCP 112 项、最终 PostgreSQL 专项 14 项通过；较早的后端全量为 1280 通过/1 条条件跳过，不冒称最终公开候选全量重跑。真实 HTTP 响应丢失、stdio 重启与原回执回查通过；无回执不允许自动补写。最终查询前后 44 张业务表不变，所有试验均使用隔离合成数据。

Required checks cover malformed/nested projections, exact decimal strings/null, Unicode/literal matching, pagination beyond 1000 customers, organization/command isolation, authentication, uncommitted/rolled-back confirmation, same-key replay, changed current state and obsolete endpoints. See [MQ01–MQ09](MCP-QUERY-RECOVERY-PLAN.md). This update does not claim new installer, client-UI, remote/mobile or factory acceptance. Older package checks below do not cover these new tools.

## preview.3 public candidate — 2026-11-04

[Public GitHub run 41860994186](https://github.com/Doublzzz/FactoryFlow/actions/runs/41860994186) on source commit `3b0273334a8ca307eff5c9ef5a3dd096d6fffbe0`: **1,235 passed / 14 skipped** on Linux with PostgreSQL 18; every build/test/style/architecture/contract/typecheck step reported success. The complete job log was retrieved. Final status rechecked on 2026-11-04: **completed / success**. The earlier publication-time metadata delay has ended; the public workflow is now confirmed successful. Platform skips and factory acceptance boundaries below remain applicable.

The independent public checkout was validated on Windows with its own Python/Node dependencies and a new disposable PostgreSQL 18 cluster. The full Python suite passed **1,248 tests, with 1 skip and no failures**, in 923.31 seconds. The skip requires an explicitly supplied original PostgreSQL build input for testing the manifest transformation. This release reuses the already transformed runtime after checking every frozen file hash; it does not claim to have rerun that transformation test. All **27 Windows factory-local tests passed**, including the Windows code-page/minimum-version contracts.

Ruff and formatting, four Node language tests, translation coverage (1,783 translations / 1,618 literal calls), architecture, OpenAPI/TypeScript drift, typecheck, frontend build and whitespace checks passed. The web build retains a greater-than-500-kB chunk warning. The dependency install reported five development-dependency audit findings; `npm audit --omit=dev` reported zero production-dependency findings. No dependency upgrades are included in this release.

The ZIP build **`e8afc55a99d89c32`** has 7,043 app files. All 7,043 frozen base files were checked before assembly; 141 backend Python source files were checked against the public source. Four backend files differed only in formatting (equal Python AST); the packaged versions now use the public source bytes. Migrations and third-party runtime inputs are retained. The frontend is built from the public login-only UI. The default data root and all 12 app command files are regenerated from the public builder, without machine-specific Smoke paths. Exact inputs/differences are described in [DISTRIBUTION](DISTRIBUTION.md).

The final ZIP passed CRC validation, was extracted, and was installed into a new directory using its bundled Python with desktop shortcuts disabled. The installed package then passed blank first setup, a synthetic order/partial-delivery/formal-statement/Excel flow, actual offline OCR inference, restart with identical saved output, and backup/restore into a separate data home. Checks used a restricted PATH and HTTP(S) proxies aimed at an unused loopback port. Test services were stopped afterwards. OCR execution does not establish recognition quality for arbitrary documents.

A headless isolated browser checked the actual public web assets at 1280, 390 and 320px in Chinese and English: account layout, overflow and logout-to-login transitions passed, with no captured page errors or external requests. API responses in this layout check were synthetic mocks; it is not a live browser business-flow check. The browser and static server were closed. Real package business checks above used the installed API.

公开候选实际验证：Windows 全量 **1,248 passed / 1 skipped**，27 项 Windows 入口合同通过；最终 ZIP 安装、空白设置、订单送货/正式对账 Excel、离线 OCR、重启及独立备份恢复通过。三种宽度、中英文账号布局通过，其 API 为合成模拟。公开包 build 为 `e8afc55a99d89c32`，与已交付的 `b4e2d4b6ea86c4b2` 分别标识。

The maintainer separately confirmed non-test local operation of the delivered base on 2026-11-04. That confirmation does not establish complete factory acceptance of this public ZIP. Clean-machine Windows 10/11, all real workflows, physical printing, arbitrary OCR documents and a user's normal double-click/browser path remain separate acceptance work. The public workflow results and remaining run-metadata limitation are recorded above; the private-repository run is not substituted for this public run.

## Historical releases

The following sections describe earlier versions and their then-current preparation/publication states.

## GitHub Actions — 2026-10-26

[Run 40316043350](https://github.com/Doublzzz/FactoryFlow/actions/runs/40316043350) passed on commit `579fdcb544aa4910a8838bae112d5d1ebe06d059` with a real PostgreSQL 18 service and matching backup tools. The Linux test result was **1003 passed, 10 skipped in 223.26s**; Windows-specific skips retain their platform reasons. The workflow also passed build, Ruff, language, architecture, contract and TypeScript checks. These results complement the 1013-test Windows run below; they do not establish a Linux product package or factory acceptance.

实际 GitHub CI 已通过；Linux 平台跳过项与下方 Windows 全量结果分别记录。发布源码 ZIP 来自版本提交，按仓库规则使用 LF 换行；Windows 包保留已验证输入字节，应用文本在换行规范化后与提交一致。

The publication source ZIP is exported from the release commit, using the repository's LF normalization. The Windows ZIP retains its validated input bytes; application text matches the commit after line-ending normalization. The following section records the earlier local preparation state.

## preview.2 public candidate — 2026-10-26

This candidate was assembled on public commit `5cfd96a382e61e52cc49d51cb17f3a89b8584f74`. Its source and packages are prepared locally; nothing from this preparation has been committed, pushed or released. The GitHub Actions workflow is configured for push/PR, but has not run on GitHub. YAML and embedded Python syntax checks do not count as a remote CI pass.

The independent public checkout used Windows 11 x64, Python 3.14.7, Node 24.19.0 and PostgreSQL 18.6. Locked dependencies were installed into new local environments from existing caches. The existing PostgreSQL developer binaries were reused with a new, disposable loopback cluster; no business database or original checkout environment was reused. The complete public Python suite passed **1013 tests, with no failures or skips, in 637.53 seconds**. This includes PostgreSQL inventory/currency transaction, reversal, replay/conflict, ownership, concurrent enforcement, migration rollback and backup/restore cases.

Ruff checks and formatting passed for 221 Python files. Architecture boundaries, OpenAPI/TypeScript contract checks, frontend typecheck and build, four Node language tests, and whitespace checks passed. The translation scan checked 1487 translations and 1330 literal message calls. The built main JavaScript chunk is 584.70 kB and retains Vite's size warning. This preparation does not add code splitting.

The final Windows ZIP has build ID `e5b753f6d3711c4c`, 174367899 bytes and SHA-256 `068bd73827985fa31ca53bd5989dff8c40b96f4045f7f7b7a4ac8a72c3f3c317`. Its 7013 archive members passed CRC and manifest checks. Application, migrations, web output, operating scripts, guides and licenses matched the public candidate byte-for-byte (147 files). Package/source membership checks found no runtime databases, private runtime credentials, private demo entry points or development-machine paths in application files.

Of 6853 third-party runtime/notice files, 6847 match preview.1 byte-for-byte. The other six differ only in RECORD hashes for virtual-environment console launchers that are not included in the package. Library code, binaries, model files, notices, dependency versions and the reviewed optional-component omission are unchanged. The matching third-party source attachment is reused without byte changes; its SHA-256 is `abbacc7cd95a1f3dd42e97ba57ab92c2bf99b9ad559c29f68aabdb8d9eee9322`.

The final ZIP was extracted and installed into a separate directory. Checks used bundled Python, an isolated PATH, external HTTP(S) proxies pointed at an unused loopback port, and fresh synthetic data directories. English installation and first-account setup passed; desktop shortcut creation was suppressed in this automated check. Chrome exercised normal local login, a 100 PCS USD order, a 30 PCS partial delivery and a saved 70.37 USD draft. The installed service then completed formal reconciliation, English Excel and archive generation, and backup/restore with identical evidence bytes. An additional installed inventory scenario opened 50 PCS, received 20, delivered 30, skipped a 10 PCS delivery, reversed the tracked delivery and counted 65 PCS. All stock entries and the final balance were identical after restore. The restored browser showed 70 PCS outstanding on the first order and 65 PCS in stock, with no console errors.

The public installed-package script separately passed blank first setup, the CNY order/delivery/formal-statement/Excel flow, actual packaged OCR inference, restart persistence and restore into a new data home. The English OCR sample returned a USD candidate but **zero parsed item rows**; rows still needed manual entry. Successful inference is not proof of usable order extraction.

All services created for these checks were stopped and private evidence retained outside the source tree. The work did not upgrade an existing installation or business database. These are checks on an existing Windows host, not clean-machine Windows 10/11 acceptance, a new Linux result, macOS support, native Excel pagination, physical printing or factory-use acceptance. Use a new data directory for this preview. GitHub Actions execution and publication remain pending.

公开候选本轮独立通过 1013 项 Python 测试，零失败、零跳过；最终安装包完成中英文流程、USD 正式对账、库存及备份恢复验证。GitHub CI 尚未运行，也尚未发布。OCR 可运行但该英文测试单未提取出明细，仍须人工录入；不把合成检查当作工厂使用验收。

## Historical preview.1 evidence

The source snapshot follows completed local synthetic checks. It is not evidence of factory production, native Excel pagination, physical printer output, overseas suitability or public release readiness.

The bilingual work passed 101 distinct Python cases in focused groups covering built-in Excel, delivery layouts, PostgreSQL export replay/conflicts, customer template preservation and historical archive behavior. Three Node language tests, explicit-message/placeholder checks, architecture, generated contract checks, TypeScript checking and an isolated web build passed. Browser checks covered Chinese/English switching with retained drafts and source text, a 390px viewport, read-only views and an interrupted export followed by authentication recovery and the same-request retry.

Existing local business query snapshots and object hashes were compared during the previous local preview update. Those private snapshots, runtime state and historical logs are deliberately not included here. This is a summary of the verified scope, not a new full-suite CI result.

The repository's purchase-order PDFs/PNGs/JSON/CSVs are newly generated synthetic examples. Their arithmetic, cross-language consistency, metadata and final rendered pages are checked separately. The CSVs are reference line data and are not a promise of direct order CSV import. The item-catalog CSV is intended for the existing reviewed material-import flow.

Reproduce focused checks using the commands in LOCAL-OPERATIONS.md. PostgreSQL/OCR/platform-dependent skips must remain visible. No automatic cloud workflow was enabled at this earlier baseline; the preview.2 candidate's prepared workflow is described above.

## Fresh source preview check — 2026-10-23

A new clone on Windows 11 x64 used freshly downloaded dependencies, managed Python 3.14.9, Node 24.19.0 and PostgreSQL 18.6. A new loopback cluster was prepared, explicitly migrated to `0013_material_pool`, and given a new synthetic local account through the interactive setup command. Real browser sign-in reached the empty first-order workspace. No original project database, objects or virtual environment was reused.

The final full Python run passed **901 tests with no failures or skips** in 546.17 seconds. During preparation, a stale test expected migration `0008` after upgrading to current head. Only that test was changed to use the existing `REVISION` constant; its rollback and evidence-preservation checks were retained. Two focused migration tests and the final full run passed after the change.

Architecture checks, the 9 architecture tests, generated OpenAPI and TypeScript checks, frontend typecheck/build, 3 language tests and message checks also passed. The final language scan covered 1388 translations and 1236 literal message calls. The build retains an approximately 559 kB main JavaScript chunk warning.

After removing separate preview entry points and their dedicated tests, **14 browser/business checks were rerun on the final UI**. They passed ordinary local login, expired-session recovery with unsaved input, manual order confirmation, exact delivery/void quantities, replay after lost responses, a 390px layout, cold restart, backup/restore and immutable evidence downloads. There were no unexpected external requests or browser runtime errors. The prepared browser test used the Codex-bundled Playwright runner and installed Chrome; neither is included in the source archive.

The six README images come from the earlier real Chinese/English product flows, with human correction explicitly recorded. See [FIRST-ORDER-UI.md](FIRST-ORDER-UI.md) and [README-SCREENSHOTS.md](README-SCREENSHOTS.md) for those image and OCR evidence boundaries. This cleanup removed optional preview controls; it did not change the normal product screens shown in the images.

The project uses MIT. License text and project-package license metadata agree, and locked dependency versions remain unchanged. Dependency licenses remain separate.

This is an independent source environment on an existing Windows host. It is not a clean-machine installer test, a cross-platform result, an exhaustive security/license audit, or factory acceptance. Installation needs internet access; OCR engine/model availability and real-document quality remain separate concerns. See [LOCAL-OPERATIONS.md](LOCAL-OPERATIONS.md) and [THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md).
