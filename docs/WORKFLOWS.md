# 从交货到收款

[English](#english) · [本地运行](LOCAL-OPERATIONS.md) · [业务规则](PRODUCT-SPEC.md)

仅用合成数据，在独立空库试。以下是可以手工复现的小例子。当前源码配套数据库版本为 `0022_receivables`。已有 preview.3 下载包未包含这些更新。

## 早上先看缺口

给“合成甲”下两张 CNY 订单，均为同一成品。A 单 60 件，昨天到期。B 单 40 件，今天到期。单价都为 2.50 元。关联成品，按盘点数开账 80 件。

问助手“今天还要交什么，成品缺多少，哪些款没收？” 使用 `factoryflow_daily_briefing`，传工厂当天的 `as_of`。应能看到逾期 60 件，今天应交 40 件。共用库存先扣除逾期需求，今天还缺 20 件。没有关联物料或未开账时，缺口为未知。此查询不会预留库存、发货或推算原料。参见[晨报验收样例](daily-briefing.md)。

## 一车送两单

按合成完工记录入库 20 件。若客户改交期，先在订单详情用“客户改单”核对原话、行号、改动前后和版本。若只要求先送一部分，按实际数量送货即可。

本例两单同车送完，分别选择 A 单 60 件和 B 单 40 件。核对每行来源和总计 100 件，按账扣库。两个订单都能查回这次送货。对账时选择这两行，采用未税最终价、不另加税，填写外部单号，导出并检查 250.00 元的草稿。只在实际完成相应步骤后登记发送。示例中的发送、回复和收款均为模拟，不对外联系。

## 客户只提一处差异

客户回复“有 10 件没收到，等复点后再结，其余全部认可。” 当作原话试算时，给助手已发的对账单 ID 和原文。使用 `factoryflow_statement_check_context`，传 `preview_reply=true` 和 `reply_text`。结果只用于核对，不保存回话或产生确认凭据。

1. 未说哪一笔时，确认差异对应 B 单，在助手中用选择的 `source_ref` 再算。仍不明确就留待核对。
2. 在 FF 登记模拟回复人的姓名、实际日期和原文，选 B 单。若已经登记，助手按选定的 `feedback_id` 读取。核对 A 单 60 件、B 单 30 件，本期拟结 225.00 元，10 件待核、差额 25.00 元。此时尚未登记客户认可。
3. 人核对无误后确认认可并选入本期。再核对费用和是否要求再次回签。若需要，收到并登记当前版本的再次回签，明确选择对应依据。不得把第一次回复当成第二次回签。本例约定无其他费用且无需再签，核对正式预览后确认结算。
4. 模拟收到 100.00 元，按实际凭据登记收款，应收余额为 125.00 元。未约定付款日，晨报将它列为“未约定”。结算、开票记录和到账分别核对。

遇到价格异议、附件、含糊或相互冲突的条款时，回到逐项核对。参见[48 行的另一个例子](statement-reply.md)。

## 回头查账

- 在“对账倒查”中选客户和先前导出的原版 Excel。浏览器计算文件摘要，改名不影响匹配。编辑过的文件可以改用导出编号、外部单号或“FF回查”索引。选择对应送货行，查到已保存的原话、认可、待核和各期结算。单独一份 Excel 不能找回没有留存的聊天。
- 查看退货减量，用送货异常记录或 `factoryflow_statement_trace` 的 `returned_quantity`。结算后的草稿行数量会随选入减少，不能用原送货量减去它来推算退货。实际退回、是否回库、换货补发分别核对。补发不能再收一次货款。
- 分客户、币种查应收。分次到账、退款、错记冲销和发票记录都有各自凭据。退款影响净收款，不自动新增债权。

## English

Use an empty synthetic environment with schema `0022_receivables`. The published preview.3 package does not include this workflow.

1. Create two CNY orders for one synthetic customer and the same finished item at CNY 2.50 each. Order A has 60 pieces due yesterday, B has 40 due today. Open stock at 80. Call `factoryflow_daily_briefing` with today’s local business date in `as_of`. Overdue demand leaves 20 pieces for today, a shortfall of 20. Unlinked or unopened balances remain unknown.
2. Record a synthetic receipt of 20 finished items. Ship all 100 pieces on one delivery, retaining both source orders. Prepare a statement with both lines and no additional tax. Check the CNY 250.00 draft and register the simulated send against the export. Keep all steps local.
3. Try “Hold 10 PCS for recount. All other items approved.” Pass the sent statement ID, `preview_reply=true` and `reply_text` to `factoryflow_statement_check_context`. This estimate saves nothing. Choose B only after checking the source. In FF, record the contact, date and actual reply. For stored text use `feedback_id` instead of `reply_text`. Check 60 pieces on A and 30 on B. The proposal is CNY 225.00, with 10 pieces worth CNY 25.00 under review.
4. Confirm the reviewed selection. Separately review fees and any required second signature. A required new signature needs its own evidence against the current version. This example assumes an explicit agreement with no other fees and no second signature. Confirm the final preview. Record an actual synthetic receipt of CNY 100.00. The balance is CNY 125.00 with no agreed due date.
5. Trace the original export by file digest, export ID, external number or source index. A retained record is required to retrieve a reply. Read credited returns from shipment exceptions or `returned_quantity` on the trace. A draft line’s remaining quantity also falls when units are selected for settlement. Subtracting it from the original delivery would misclassify those units as returns.

Use manual review for ambiguous terms, attachments, pricing disputes or conflicting evidence. The briefing neither reserves stock nor processes payments. Keep customers, units and currencies separate.
