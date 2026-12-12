# Status / 当前状态

## Source update / 源码更新 — 2026-12-12

当前源码为 `0022_receivables`。已加入订单行交期和客户改单、合并送货、退货与补发、尾数结清、对账倒查、按回复集中核对和应收。只读助手可以先试算未登记的回复，再由人核对、保存。正式结算另行确认，收款以实际记录为准。

The source now includes per-line due dates, amendments, grouped deliveries, returns, replacements, closed remainders, statement tracing, reply estimates, reviewed batch selection and receivables. The default MCP viewer has eleven read-only tools including a daily briefing. An isolated, opt-in synthetic operator adds two order tools. Original intake and [paired chat orders](MOBILE-CHAT-CONFIRM-V2.md#english) are separate connectors.

[合成示例 / Walkthrough](WORKFLOWS.md) · [运行说明 / Local setup](LOCAL-OPERATIONS.md) · [核验范围 / Verification](VERIFICATION.md)

**Windows 仍为 preview.3。** This source revision does not update the existing ZIP or certify a new installation, a particular phone client or factory use. Earlier observations below describe only their dated builds.

## Source update / 源码更新 — 2026-11-18

The current source includes the 2026-11-17 portable FF + MCP build mode, separate original-order intake and text-only statement-reply checks. Seven default read tools; nine with explicit synthetic order preview/confirmation; intake is a separate one-tool operator connector. Schema remains `0018_purchase_documents`. See [MCP setup](../apps/mcp/README.en.md), [portable instructions](PORTABLE-AI-GUIDE-en.txt) and [verification](VERIFICATION.md).

FF 页内、豆包工作、WorkBuddy 已读取同一合成回复上下文；人选回复并核对后通过原表单操作。附件未读，不推断收款。两条手机路径已接收同一合成 PDF，复用原件/识别记录，止于待确认，正式订单为零。独立合成验证不代表真实工厂材料或所有设备验收。

This is a source update. The existing preview.3 Windows ZIP and release tag remain unchanged; a new portable binary is pending second-machine acceptance. It does not switch existing installations or claim new clean-machine/factory acceptance. Historical records below retain their dated scope and results.

## v0.1.0-preview.3 — 2026-11-04

Public Windows build: `e8afc55a99d89c32`. Local Windows validation: 1,248 passed / 1 skipped; final ZIP installation and isolated backup/restore passed. Public GitHub CI is confirmed **completed / success** (1,235 passed / 14 skipped on Linux), as detailed in [VERIFICATION](VERIFICATION.md).

Current source includes supplier purchasing, raw-material inventory, a small production workflow, reviewed purchase-document input and the latest local-installation/OCR/account-layout fixes. Schema head is `0018_purchase_documents`. See [release notes](RELEASE-NOTES.md) for the complete scope and [verification](VERIFICATION.md) for actual checks.

维护者已确认本版所基于的交付版本 `b4e2d4b6ea86c4b2` 在非测试本机部署并跑通。公开构建单独编号和检查；真实业务、OCR、打印及其他设备仍保留验收边界。MIT 署名与许可证继续保留。

The sections below are historical release records; their scope and pending statements describe those earlier versions.

以下是历史版本记录，不能替代本版状态。

## v0.1.0-preview.2 — 2026-10-26

This source targets [v0.1.0-preview.2](https://github.com/Doublzzz/FactoryFlow/releases/tag/v0.1.0-preview.2), a Windows developer preview. The [first GitHub Actions run](https://github.com/Doublzzz/FactoryFlow/actions/runs/40316043350) passed on commit `579fdcb544aa4910a8838bae112d5d1ebe06d059`. Release availability is shown on the release page; preview.1 remains available. The public-source update starts from `5cfd96a382e61e52cc49d51cb17f3a89b8584f74`.

本源码对应 preview.2 Windows 开发者预览，已取得实际 GitHub CI 通过结果；下载状态以版本页面为准，旧 preview.1 保留。

The preview.2 source includes:

- Optional finished-goods opening balances, receipts, physical counts and immutable movements. Deliveries can deduct stock or explicitly skip it; shortages require confirmation, and voiding reverses the original movements. Historical deliveries are not deducted retroactively. Raw materials, purchasing, production/BOM and costing remain outside scope.
- CNY and USD orders and statements, with fixed order currency after confirmation and separate statements per currency. Interface language does not change currency. There is no exchange conversion, payment processing or foreign tax compliance.
- English Windows installation, first-use local account setup and operating commands, alongside the Chinese entry points. See the [English offline guide](FACTORY-OFFLINE-GUIDE-en.txt).
- English built-in outputs and new archives with a fixed generation language. Customer-entered text, customer templates, custom layout wording and older generated files retain their original content.

本版包含可选成品库存、CNY/USD 分币种订单与对账、英文 Windows 独立使用入口及新英文归档；不扩展到采购、原材料、生产/BOM、成本、收付款、换汇或海外税务。

The schema head is `0015_order_currencies`, following `0014_finished_goods_inventory`; preview.1 used `0013_material_pool`. Migration is an explicit administration operation. Import and startup do not migrate or reset a database. See [local operations](LOCAL-OPERATIONS.md) before running source or handling a backup.

当前迁移头为 `0015_order_currencies`。升级必须显式执行，启动不会自动迁移或重置数据；预览版继续保留 README 中的备份与兼容性限制。

The independent public-candidate run passed 1013 Python tests with no failures or skips. Source/contract/build checks and final Windows ZIP installation, CNY/USD workflows, optional inventory, OCR execution and backup/restore checks passed. The final package build is `e5b753f6d3711c4c`. Exact evidence and limits are in [VERIFICATION](VERIFICATION.md); GitHub CI results are linked above. Reproduction commands and PostgreSQL setup are in [CONTRIBUTING](../CONTRIBUTING.md).

公开候选独立通过 1013 项测试，最终安装包及恢复核对通过；详细范围见验证记录。GitHub CI 已实际通过，记录见上方链接。合成检查不等于工厂业务验收。
