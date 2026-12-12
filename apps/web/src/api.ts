import { getLocale, msg, type Locale, type UiMessage } from "./i18n";
import { createFactoryFlowClient, type components } from "@factoryflow/api-client";

export type Receivable = components["schemas"]["ReceivableDetail"];
export type ReceivableEntryInput = components["schemas"]["ReceivableEntryInput"];
export type Schemas = components["schemas"];
export type ArchiveSettings = Schemas["ArchiveSettings"];
export type ArchiveSource = Schemas["ArchiveSource"];
export type ArchivePreview = Schemas["ArchivePreview"];
export type ArchivePreviewRequest = Schemas["ArchivePreviewRequest"];
export type ArchiveBatch = Schemas["ArchiveBatch"];
export type ArchiveRule = ArchiveSettings["rule"];
export type Statement = Schemas["StatementDetail"];
export type StatementDraft = Schemas["DraftInput"];
export type StatementCandidate = Schemas["StatementCandidate"];
export type StatementExport = Schemas["StatementExportDetail"];
export type StatementSettings = Schemas["StatementSettingsDetail"];
export type StatementTemplate = Schemas["TemplateDetail"];
export type TemplateMapping = Schemas["TemplateMapping"];
export type StatementAdjustment = Schemas["AdjustmentInput"];
export type Session = Schemas["SessionResponse"];
export type Customer = Schemas["CustomerResponse"];
export type Material = Schemas["MaterialResponse"];
export type InventoryDetail = Schemas["InventoryDetail"];
export type InventoryAccount = Schemas["InventoryAccount"];
export type InventoryEntry = Schemas["InventoryEntry"];
export type RawInventoryEntry = Schemas["RawInventoryEntry"];
export type RawInventoryDetail = Schemas["RawInventoryDetail"];
export type Supplier = Schemas["SupplierResponse"];
export type PurchaseOrder = Schemas["PurchaseOrderResponse"];
export type PurchaseReceipt = Schemas["PurchaseReceiptResponse"];
export type ProductionOrder = Schemas["ProductionResponse"];
export type ProductionIssue = Schemas["ProductionIssue"];
export type ProductionCompletion = Schemas["ProductionCompletion"];
export type InventoryItem = Schemas["InventoryItem"];
export type MaterialInput = Schemas["MaterialInput"];
export type MaterialCode = Schemas["MaterialCodeResponse"];
export type MaterialChoice = Schemas["OrderMaterialChoice"];
export type MaterialImportFile = Schemas["MaterialImportFile"];
export type MaterialImportInput = Schemas["MaterialImportInput"];
export type MaterialImportChoice = Schemas["MaterialImportChoice"];
export type MaterialImportInspection = Schemas["MaterialImportInspection"];
export type MaterialImportPreview = Schemas["MaterialImportPreview"];
export type MaterialImportResult = Schemas["MaterialImportResult"];
export type OrderInput = Schemas["OrderInput"];
export type OrderDetail = Schemas["OrderDetail"];
export type OrderPreview = Schemas["OrderPreview"];
export type OpenLine = Schemas["OpenLine"];
export type Evidence = Schemas["EvidenceResponse"];
export type DeliveryInput = Schemas["DeliveryInput"];
export type Delivery = Schemas["DeliveryDetail"];
export type DeliverySummary = Schemas["DeliverySummary"];
export type DeliveryLayout = Schemas["DeliveryLayoutDetail"];
export type DeliveryLayoutConfig = Schemas["DeliveryLayoutConfig"];
export type Extraction = Schemas["ExtractionDetail"];
export type SourceSummary = Schemas["SourceSummary"];

export type ChatOrderSettings = Schemas["Setting"];
export type ChatOrderCredentials = Schemas["Issued"];

const client = createFactoryFlowClient();
let csrfToken = "";
export const setCSRF = (value: string) => { csrfToken = value; };
const options = () => ({ signal: AbortSignal.timeout(15000), headers: { "X-CSRF-Token": csrfToken } });
const commandOptions = (key: string) => ({ ...options(), params: { header: { "Idempotency-Key": key } } });

export class ApiError extends Error {
  constructor(message: string, public code: string, public status: number, public field?: string | null) { super(message); }
}

function value<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.data !== undefined && result.response.ok) return result.data;
  const error = result.error as Schemas["ErrorResponse"] | undefined;
  if (error?.code === "LOGIN_REQUIRED") window.dispatchEvent(new Event("factoryflow:session-expired"));
  throw new ApiError(error?.message ?? "本地服务暂时不可用，请重试。", error?.code ?? "SERVICE_UNAVAILABLE", result.response.status, error?.field);
}

const serviceErrors: Record<string, string> = {
  "ORDER_AMENDMENT_CONFIRMATION_REQUIRED": "请先明确确认本次客户改单。",
  "ORDER_AMENDMENT_BELOW_FULFILLED": "新数量不能低于已交与已结清之和。",
  "ORDER_AMENDMENT_NO_CHANGE": "本次数量和交期没有变化。",
  "RECEIVABLE_NOT_FOUND": "未找到该客户的正式应收，请刷新。",
  "RECEIVABLE_NOT_FORMAL": "只有正式结算才能登记收款。",
  "RECEIVABLE_TERMS_FIXED": "到期与条款快照已固定。",
  "RECEIVABLE_AMOUNT_INVALID": "金额须大于零，最多两位小数。",
  "RECEIVABLE_REVERSAL_INVALID": "原记录不匹配或已经作废，请刷新核对。",
  "RECEIVABLE_REFUND_DEPENDENCY": "已有实退，请先核对退款，不能作废这笔收款。",
  "RECEIVABLE_OVERPAYMENT": "收款超过当前剩余应收，请核对。",
  "RECEIVABLE_REFUND_EXCEEDED": "实退超过有效收款余额，请核对。",
  "RECEIVABLE_INVOICE_EXCEEDED": "开票超过尚未开票的结算金额，请核对。",

  "STATEMENT_CHECK_TOO_LARGE": "本次资料超过检查范围，请缩小明细或回复范围后再试。",
  "STATEMENT_TRACE_NOT_FOUND": "尚无这条来源的对账追溯记录。反馈未登记时无法还原。",
  "STATEMENT_TRACE_TOO_LARGE": "回查记录较多，请使用完整来源回查索引或联系管理员核对。",
  "STATEMENT_CHECK_STALE": "资料已变化，这份结果已过期。请刷新后重新检查。",
  "STATEMENT_CHECK_TEXT_REQUIRED": "文字不足，请先补充客户原话。",
  "STATEMENT_AI_NOT_CONFIGURED": "本机尚未配置 AI 检查，可继续人工对账。",
  "STATEMENT_AI_AUTH_FAILED": "模型服务认证失败，请检查 API Key 配置。",
  "STATEMENT_AI_QUOTA_EXHAUSTED": "模型服务额度不足，可继续人工对账。",
  "STATEMENT_AI_RATE_LIMITED": "模型服务请求过多，请稍后手动重试。",
  "STATEMENT_AI_TIMEOUT": "模型回复超时，本次未修改对账记录。",
  "STATEMENT_AI_UNAVAILABLE": "模型服务暂不可用，可继续人工对账。",
  "STATEMENT_AI_MODEL_UNAVAILABLE": "当前配置的模型不可用，请检查模型设置。",
  "STATEMENT_AI_REDIRECT_REFUSED": "模型服务地址异常，本次请求已停止。",
  "STATEMENT_AI_INVALID_RESPONSE": "模型回复未通过引用或格式校验，请人工核对。",
  "PURCHASE_SHEET_INVALID": "无法读取这份Excel，请另存为.xlsx后重试。",
  "PURCHASE_SHEET_UNSUPPORTED": "Excel含不支持的格式，请移除筛选、宏、外链或复杂对象后重试。",
  "PURCHASE_SHEET_LIMIT": "Excel上限为2MiB、300行、30列；解压后不超过20MiB。",
  "PURCHASE_SHEET_HIDDEN_DATA": "Excel含隐藏的非空数据，请取消隐藏并核对后重新上传。",
  "PURCHASE_SHEET_MULTIPLE_SHEETS": "Excel需要一个非空工作表，请拆分文件后重新上传。",
  "PURCHASE_SHEET_MAPPING": "请核对Excel表头行、明细范围及字段列。",
  "PURCHASE_SHEET_MERGED_DETAIL": "Excel明细包含合并单元格，请展开为独立行后重新上传。",
  "PURCHASE_IMPORT_TOO_MANY_LINES": "采购单超过200条明细，请拆分文件后重新导入。",
  "PURCHASE_SHEET_REQUIRED": "请先读取Excel原件，再核对采购单。",
  "PURCHASE_EXTRACTION_REQUIRED": "请先读取Excel原件，再核对采购单。",
  "SOURCE_PURPOSE_MISMATCH": "这份原件的用途不符，请从对应入口重新导入。",
  "SOURCE_RUN_MISMATCH": "提取结果不属于所选原件，请重新读取。",
  "PURCHASE_SOURCE_REQUIRED": "请选择采购原件后再保存。",
  "SOURCE_DECIMAL_INVALID": "价格或金额须为非负十进制文本，最多18位整数和6位小数。",
  "PRODUCTION_UNIT_MISMATCH": "生产单位与成品基本单位不一致或尚未核实，请先核对订单及物料。",
  "PRODUCTION_NOT_FOUND": "未找到这张生产单，请重新查询。",
  "PRODUCTION_SOURCE_CHANGED": "订单已修订、删除或改绑物料，请核对来源后重新安排生产。",
  "PRODUCTION_MATERIAL_REQUIRED": "请先在订单明细关联成品，再安排生产。",
  "PRODUCTION_CLOSED": "生产单已关闭，不能新增领料或完工。",
  "PRODUCTION_POSITIVE_QUANTITY_REQUIRED": "生产计划和领退料数量必须大于零。",
  "PRODUCTION_EMPTY_COMPLETION": "合格数量与报废数量不能同时为零。",
  "PRODUCTION_EXCEEDS_PLAN": "本次合格数量超过剩余生产计划，请核对已完工数量。",
  "PRODUCTION_COMPLETION_NOT_FOUND": "未找到这笔完工记录，请重新读取。",
  "PRODUCTION_COMPLETION_VOID": "这笔完工已作废，请重新读取。",
  "PRODUCTION_RECEIPT_IN_USE": "当前成品库存不足以冲回这笔完工，请先核对出入库。",
  "PRODUCTION_ISSUE_MISMATCH": "原领料记录不属于这张生产单，请重新选择。",
  "PRODUCTION_INVENTORY_MISMATCH": "完工与库存记录不一致，本次操作未保存。",
  "MATERIAL_KIND_MISMATCH": "物料类别不符，请从对应的成品或原料入口选择。",
  "SUPPLIER_NOT_FOUND": "未找到这家供应商，请重新查询。",
  "SUPPLIER_INACTIVE": "供应商已停用，不能登记新的采购或收料。",
  "PURCHASE_ORDER_NOT_FOUND": "未找到这张采购单，请重新查询。",
  "PURCHASE_RECEIPT_NOT_FOUND": "未找到这张收料单，请重新查询。",
  "PURCHASE_ORDER_CLOSED": "采购单已关闭，不能继续收料。",
  "PURCHASE_ORDER_UNAVAILABLE": "采购单已关闭或供应商不一致，请核对采购单。",
  "PURCHASE_LINE_NOT_FOUND": "采购明细不属于这张采购单，请重新选择。",
  "PURCHASE_LINE_DUPLICATE": "同一采购明细只能填写一次，请合并本次收料数量。",
  "PURCHASE_LINE_MATERIAL_MISMATCH": "收料原料与采购明细不一致，请重新选择。",
  "PURCHASE_OVER_RECEIPT": "本次收料超过采购未收数量，请核对后重新登记。",
  "PURCHASE_RECEIPT_NOT_ACTIVE": "这张收料单已作废，请重新读取。",
  "PURCHASE_RECEIPT_INSUFFICIENT_BALANCE": "当前原料库存不足以冲回整张收料单，请先核对实际出入库。",
  "PURCHASE_INVENTORY_MISMATCH": "收料与库存记录不一致，本次操作未保存。",
  "PURCHASE_QUANTITY_INVALID": "采购或收料数量必须大于零，并使用已核实的基本单位。",
  "RAW_INVENTORY_INSUFFICIENT": "原料库存不足，领用数量不能超过当前余额。",
  "RAW_RETURN_REQUIRES_ISSUE": "退料必须关联原领用记录，请重新选择。",
  "RAW_RETURN_EXCEEDS_ISSUED": "累计退料不能超过这次领用的数量，请核对已退数量。",
  "RAW_RECEIPT_REQUIRES_SUPPLIER": "原料入库请从采购与收料登记供应商收料。",
  "PURCHASE_NUMBER_EXISTS": "这个单号已存在，请查看已有单据或换一个号码。",
  "INVENTORY_ALREADY_OPEN": "这个物料已经开始记录库存，请重新读取当前余额。",
  "INVENTORY_NOT_MANAGED": "这个物料还未开账，请先按当前实物数量开始记录。",
  "INVENTORY_UNIT_REQUIRED": "请先在物料池核实基本单位，再开始记录库存。",
  "INVENTORY_UNIT_MISMATCH": "订单单位与库存单位不同或尚未核实；请核对，或明确选择本次只记送货。",
  "INVENTORY_SHORTAGE": "账面库存不足。实物已发出时，请明确确认入库尚未登记；也可取消本次同步。",
  "INVENTORY_POSITIVE_QUANTITY_REQUIRED": "入库数量必须大于零。",
  "INVENTORY_RECEIPT_IN_USE": "作废这笔入库会使库存为负，请先核对实际出入库。",
  "INVENTORY_RECEIPT_NOT_ACTIVE": "这条记录不是可作废的入库，或已经作废。",
  "INVENTORY_ENTRY_NOT_FOUND": "未找到这条库存流水，请重新读取。",
  "QUANTITY_OUT_OF_RANGE": "数量超出当前支持范围，请核对输入。",
  "MATERIAL_IMPORT_INVALID_FILE": "无法读取这份文件，请另存为 UTF-8 CSV 或单内容工作表的 xlsx 后重试。",
  "MATERIAL_IMPORT_UNSUPPORTED": "这份文件含不支持的格式，请移除公式、宏、外链、合并、隐藏内容或复杂对象，另存为明细表后重试。",
  "MATERIAL_IMPORT_LIMIT": "导入上限为 2 MiB、2,000 条数据、30 列；请缩小或分批，xlsx 解压后不超过 20 MiB。",
  "MATERIAL_IMPORT_MAPPING": "表头、字段列或逐行处理选择不合适，请重新核对。",
  "MATERIAL_IMPORT_STALE": "物料或客户料号已变化，本次没有导入。请重新预览后核对。",
  "MATERIAL_IMPORT_UNRESOLVED": "还有待处理的明细，或没有选择任何可导入明细，请核对后再确认。",
  "NOT_CONFIGURED": "本地服务尚未配置。",
  "LOGIN_REQUIRED": "请先登录。",
  "AUTH_FAILED": "账号或密码不正确，连续失败后请稍后再试。",
  "WRITE_FORBIDDEN": "此账号只有查看权限。",
  "CSRF_REQUIRED": "登录状态已变化，请刷新后重试。",
  "ORDER_NUMBER_EXISTS": "该客户已有这个订单号，请查看或恢复原订单。",
  "CUSTOMER_EXISTS": "该客户已存在，请直接选择。",
  "VERSION_CONFLICT": "记录已经变化，请刷新后核对。",
  "DELIVERY_LAYOUT_INVALID": "版面设置不合适，请检查文字长度、纸张可用尺寸及各列总宽度。",
  "ARCHIVE_PREVIEW_STALE": "来源文件已经变化，请刷新文件列表并重新预览。",
  "ARCHIVE_NOT_CONFIGURED": "尚未配置工作归档目录，请联系本机维护人员。",
  "ARCHIVE_STALE": "这一批文件已属于历史快照，请核对后选择下载历史 ZIP。",
  "ARCHIVE_COPY_CONFLICT": "本机副本与保存的内容不一致，已停止写入，请保留现场并联系维护人员。",
  "ARCHIVE_COPY_FAILED": "本机文件写入未完成，可以重试这一批次。",
  "ARCHIVE_RETRY": "同时有记录变化，请重试本次操作。",
  "ARCHIVE_NOT_READY": "这一批文件尚未生成，请先生成或重试。",
  "ARCHIVE_LIMIT_EXCEEDED": "本次文件总量超过 50 MiB，请分批整理。",
  "IDEMPOTENCY_CONFLICT": "这次提交的内容已变化，请重新核对后提交。",
  "UNIT_REQUIRES_INTEGER_QUANTITY": "该单位的数量必须是整数。",
  "QUANTITY_INVALID_FORMAT": "数量须为非负十进制文本，最多三位小数。",
  "DELIVERY_HAS_REPLACEMENTS": "这张送货单有有效补发，请先核对补发记录。",
  "DELIVERY_HAS_RETURNS": "这张送货单有有效退货，不能直接作废。",
  "REPLACEMENT_SOURCE_INVALID": "请选择有效的普通送货，补发日期不能早于原送货。",
  "REPLACEMENT_EXCEEDS_SOURCE": "累计补发不能超过原送货行数量，请核对补发记录。",
  "DELIVERY_KIND_MISMATCH": "送货类型不一致，请重新读取送货单。",
  "RETURN_SOURCE_INVALID": "请选择有效的普通送货，退货日期不能早于原送货。",
  "RETURN_EXCEEDS_DELIVERY": "累计退货不能超过原送货数量。",
  "RETURN_HAS_STATEMENT_CLAIMS": "这部分数量已对账或待核，请先核对相关对账单。",
  "RETURN_STOCK_UNTRACKED": "原送货没有扣减库存，请按待检登记。",
  "RETURN_STOCK_CONSUMED": "这笔回库的库存已用掉，不能直接撤回。",
  "REVERSAL_PREDATES_SOURCE": "撤回日期不能早于原记录。",
  "ADJUSTMENT_ALREADY_REVERSED": "这笔记录已撤回，请刷新后核对。",
  "ADJUSTMENT_NOT_FOUND": "找不到这笔记录，请重新读取。",
  "DELIVERY_EXCEEDS_REMAINING": "本次送货数量超过未交数量，请刷新订单后核对。",
  "DELIVERY_SOURCE_CONFLICT": "送货来源已变化或不属于当前订单，请刷新后核对。",
  "DELIVERY_INVALID_LINES": "请选择不同的订单明细，送货数量必须大于零。",
  "DELIVERY_NOT_ACTIVE": "这张送货单已经作废，不能再次作废。",
  "ACTIVE_DELIVERY_BLOCKS_CHANGE": "订单还有有效送货，不能修订或删除。",
  "FILE_TYPE_UNSUPPORTED": "仅支持 PNG、JPEG 和 PDF，请检查文件格式。",
  "FILE_TOO_LARGE": "文件超过 10 MiB，请拆分后重试。",
  "EXTRACTION_BUSY": "本地识别正在处理另一份文件，请稍后重试。",
  "SOURCE_ALREADY_IMPORTED": "这份原件已经生成单据，请重新打开已上传原件查看。",
  "STATEMENT_EXPORTED_USE_VOID": "草稿已有导出，请填写原因并选择作废，历史文件会保留。",
  "STATEMENT_EXPORT_REVIEW_REQUIRED": "请先处理待核对调整、负金额或空明细，再导出。",
  "STATEMENT_EXPORT_STALE": "此文件对应旧版本，请在导出记录中选择查看历史文件。",
  "STATEMENT_EXPORT_NOT_READY": "文件尚未生成，请在导出记录中重试。",
  "STATEMENT_TEMPLATE_INVALID": "请选择支持的 Excel 排版。",
  "STATEMENT_TEMPLATE_UNSUPPORTED": "此模板含首版无法可靠保留的格式。请用单工作表 .xlsx，移除宏、外链、图片图表、保护或复杂对象后重试。",
  "STATEMENT_TEMPLATE_FILE_LIMIT": "模板超过上限：2 MiB、300 行、30 列；请缩小模板范围。",
  "STATEMENT_TEMPLATE_MAPPING": "字段位置不完整、重叠、隐藏或不符合明细区布局，请核对标注位置。",
  "STATEMENT_TEMPLATE_FORMULA": "模板有字段位置以外的公式。请移除公式或把该位置绑定为系统计算字段。",
  "STATEMENT_TEMPLATE_FILE_CHANGED": "当前文件与检查时不同，请重新上传并确认位置。",
  "STATEMENT_TEMPLATE_NOT_FOUND": "没有找到该客户的模板版本。",
  "STATEMENT_TEMPLATE_COVERAGE": "此模板缺少本单税费或调整位置，请补齐后导入，或使用内置模板。",
  "STATEMENT_TEMPLATE_OUTPUT_LIMIT": "此模板一次最多输出 1000 条明细，请使用内置模板。",
  "STATEMENT_TEMPLATE_TEXT_LIMIT": "文字超出此模板单行可完整打印的范围。请加宽或合并该字段的横向空间，或使用能完整呈现该内容的排版。",
  "STATEMENT_PERIOD_EXISTS": "该客户、期间和币种已有对账单，请打开原草稿或重开已放弃草稿。",
  "CURRENCY_REQUIRED": "请选择 CNY 人民币或 USD 美元。",
  "ORDER_CURRENCY_IMMUTABLE": "已确认订单的币种不能修改，请新建正确币种的订单。",
  "STATEMENT_CURRENCY_IMMUTABLE": "对账单币种不能修改，请新建相应币种的对账单。",
  "STATEMENT_CURRENCY_MISMATCH": "这条明细的币种与对账单不同，请在相应币种的对账单处理。",
  "STATEMENT_QUANTITY_EXCEEDED": "结算数量超过可用送货数量，请刷新后核对。",
  "STATEMENT_SOURCE_INVALID": "送货来源已变化或不属于这个客户，请重新核对。",
  "STATEMENT_REASON_REQUIRED": "请填写调整、暂缓或部分结算的原因。",
  "STATEMENT_STATE_CONFLICT": "对账草稿状态已变化，请刷新后核对。",
  "STATEMENT_DECIMAL_INVALID": "价格、税率或调整金额格式与精度不符合要求。",
  "STATEMENT_AMOUNT_OUT_OF_RANGE": "金额超出当前支持范围，请核对输入。",
  "STATEMENT_LIFECYCLE_NOT_FOUND": "找不到对应的认可、分配或待核对记录。",
  "STATEMENT_EVIDENCE_MISMATCH": "确认依据与当前客户、来源或发送版本不一致，请重新核对。",
  "STATEMENT_PREVIEW_STALE": "预览后记录已有变化，请重新预览并核对影响。",
  "STATEMENT_REPLY_UNCLEAR": "客户回复中没有明确的认可范围或数量。请核实原话和附件，逐项处理。",
  "STATEMENT_REPLY_MANUAL": "这张单暂不能整批处理。请核对发送版本、已处理明细和费用，逐项登记。",
  "STATEMENT_REPLY_CONFIRMATION_REQUIRED": "请先核对客户原话、送货明细和金额，再确认选入本期。",
  "STATEMENT_QUANTITY_REQUIRED": "本次数量必须大于零。",
  "STATEMENT_PRICE_REQUIRED": "请填写人工确认的单价。",
  "STATEMENT_TARGET_MISMATCH": "认可的目标期间与本单不同，请先明确归期。",
  "STATEMENT_PRICE_CONFLICT": "同一草稿来源已有不同单价，请先核对原行。",
  "STATEMENT_APPROVED_SOURCE_PROTECTED": "来源已有认可或正式结算，不能直接作废送货。请保留历史并人工处理异常。",
  "STATEMENT_UNAPPROVED_QUANTITY": "仍有未认可的草稿数量，请先明确认可或待核对去向。",
  "STATEMENT_FEES_UNKNOWN": "费用尚未完整核对，暂不能正式确认。",
  "STATEMENT_RECONFIRMATION_UNKNOWN": "再次回签要求未知，请核对客户要求。",
  "STATEMENT_RECONFIRMATION_EVIDENCE_REQUIRED": "请先登记本期收到的回签或确认反馈。",
  "STATEMENT_ADJUSTMENTS_REVIEW": "费用调整需要重新核对并保存。",
  "STATEMENT_RELATED_FEES_REVIEW": "此正式更正关联来源费用，首版需人工处理异常。",
  "STATEMENT_AMOUNT_UNCONFIRMED": "最终金额未知或为负，不能正式确认。",
  "STATEMENT_EMPTY_SETTLEMENT": "当前没有结算明细或已认可转期记录。",
  "STATEMENT_NO_PENDING_QUANTITY": "没有可延期的待结数量，或目标期早于来源日期。",
  "STATEMENT_FORMAL_CORRECTION_REQUIRED": "认可已有正式结算，请从对应正式单进行有据更正。",
  "STATEMENT_REAPPROVAL_REQUIRED": "增加数量需要另行承接来源并取得认可。",
  "STATEMENT_DOWNSTREAM_EFFECTS": "存在后续正式引用、退货或其他影响，首版需人工处理异常。"
};

export function message(error: unknown): UiMessage {
  if (!(error instanceof ApiError)) return msg("未收到本地服务的响应，请检查连接后重试。");
  const materialErrors: Record<string, string> = {
    MATERIAL_CODE_EXISTS: "这个我方料号已存在，请选择已有物料或换一个号码。",
    MATERIAL_NUMBER_BUSY: "自动编号暂未成功，请重试或填写自己的料号。",
    MATERIAL_VERSION_CONFLICT: "物料资料已被更新，请重新选择后再保存。订单也可以暂不关联物料。",
    MATERIAL_MAPPING_CONFLICT: "客户料号对应已变化，请重新核对，不能覆盖旧预览。",
    MATERIAL_IDENTITY_IMMUTABLE: "已填写的规格和单位不在这里换成另一种货物；可新建物料后更正订单关联。",
    MATERIAL_INACTIVE: "这条物料已停用，请选择其他物料或暂不关联。",
    MATERIAL_NOT_FOUND: "未找到这条物料，请重新查询。",
    MATERIAL_LINE_NOT_CURRENT: "订单明细已修订，请刷新后操作当前明细。",
  };
  let key = materialErrors[error.code] ?? serviceErrors[error.code] ?? "操作未完成，请核对输入或本地服务状态。";
  if (error.code === "STATEMENT_EXTERNAL_NUMBER_INVALID") key = "客户外部单号须为 120 字以内，不能含换行或控制字符。";
  if (error.code === "STATEMENT_EXTERNAL_NUMBER_MISMATCH") key = "外部单号与发送依据或待核对记录不一致，请核对号码后重新发送或承接。";
  if (error.code === "STATEMENT_TEMPLATE_COVERAGE" && error.field === "external_document_number") key = "客户模板需要外部送货／退货单号，请为每条明细填写后再导出。";
  if (error.code === "SERVICE_UNAVAILABLE") key = "本地服务暂时不可用，请重试。";
  if (error.code === "DEMO_UNAVAILABLE") return msg("演示入口暂未就绪（{0}），请重新连接后再试。", [error.status]);
  const fields: Record<string, string> = { full_name: "客户名称", customer_id: "客户", order_number: "客户订单号", business_date: "订单日期", currency: "币种", lines: "订单明细", description: "品名", quantity: "数量", unit: "单位", source_unit_price: "订单单价", source_amount: "原单金额", reason: "操作原因", password: "密码", username: "账号" };
  const parts = error.field?.split(".") ?? [];
  const name = fields[parts.at(-1) ?? ""];
  if (!name) return msg(key);
  return parts[0] === "lines" && /^\d+$/.test(parts[1] ?? "")
    ? msg("{0}（第 {1} 行：{2}）", [msg(key), Number(parts[1]) + 1, msg(name)])
    : msg("{0}（{1}）", [msg(key), msg(name)]);
}

export const api = {
  receivables: (customer_id: string, currency: "CNY" | "USD", cursor?: string) => client.GET("/api/v1/receivables", { ...options(), params: { query: { customer_id, currency, ...(cursor ? { cursor } : {}), limit: 50 } } }).then(value),
  receivable: (statement_id: string) => client.GET("/api/v1/receivables/{statement_id}", { ...options(), params: { path: { statement_id } } }).then(value),
  receivableTerms: (statement_id: string, body: Schemas["PaymentTermsInput"], key: string) => client.POST("/api/v1/receivables/{statement_id}/terms", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  receivableEntry: (statement_id: string, action: "receipt" | "refund" | "invoice" | "void" | "invoice_cancel", body: ReceivableEntryInput, key: string) => client.POST("/api/v1/receivables/{statement_id}/entries/{action}", { ...options(), params: { path: { statement_id, action }, header: { "Idempotency-Key": key } }, body }).then(value),
  chatOrderSettings: () => client.GET("/api/v1/chat-orders/settings", { ...options(), cache: "no-store" }).then(value),
  enableChatOrders: (regenerate = false) => client.POST("/api/v1/chat-orders/settings/enable", { ...options(), cache: "no-store", body: { regenerate } }).then(value),
  disableChatOrders: () => client.POST("/api/v1/chat-orders/settings/disable", options()).then(value),
  productionOrders: (q = "", offset = 0, order_id?: string) => client.GET("/api/v1/production-orders", { ...options(), params: { query: { q, offset, limit: 50, ...(order_id ? { order_id } : {}) } } }).then(value),
  productionOrder: (production_id: string) => client.GET("/api/v1/production-orders/{production_id}", { ...options(), params: { path: { production_id } } }).then(value),
  createProduction: (body: Schemas["ProductionInput"], key: string) => client.POST("/api/v1/production-orders", { ...commandOptions(key), body }).then(value),
  productionIssues: (production_id: string, offset = 0) => client.GET("/api/v1/production-orders/{production_id}/issues", { ...options(), params: { path: { production_id }, query: { offset, limit: 50 } } }).then(value),
  productionCompletions: (production_id: string, offset = 0) => client.GET("/api/v1/production-orders/{production_id}/completions", { ...options(), params: { path: { production_id }, query: { offset, limit: 50 } } }).then(value),
  issueProduction: (production_id: string, body: Schemas["ProductionIssueInput"], key: string) => client.POST("/api/v1/production-orders/{production_id}/issues", { ...options(), params: { path: { production_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  returnProduction: (production_id: string, issue_id: string, body: Schemas["ProductionMaterialInput"], key: string) => client.POST("/api/v1/production-orders/{production_id}/issues/{issue_id}/returns", { ...options(), params: { path: { production_id, issue_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  completeProduction: (production_id: string, body: Schemas["ProductionCompletionInput"], key: string) => client.POST("/api/v1/production-orders/{production_id}/completions", { ...options(), params: { path: { production_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  voidProduction: (production_id: string, completion_id: string, body: Schemas["ProductionTransitionInput"], key: string) => client.POST("/api/v1/production-orders/{production_id}/completions/{completion_id}/void", { ...options(), params: { path: { production_id, completion_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  closeProduction: (production_id: string, body: Schemas["ProductionTransitionInput"], key: string) => client.POST("/api/v1/production-orders/{production_id}/close", { ...options(), params: { path: { production_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  suppliers: (q = "", offset = 0) => client.GET("/api/v1/suppliers", { ...options(), params: { query: { q, offset, limit: 50 } } }).then(value),
  createSupplier: (body: Schemas["SupplierInput"], key: string) => client.POST("/api/v1/suppliers", { ...commandOptions(key), body }).then(value),
  updateSupplier: (supplier_id: string, body: Schemas["SupplierUpdate"], key: string) => client.POST("/api/v1/suppliers/{supplier_id}", { ...options(), params: { path: { supplier_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  purchaseOrders: (q = "", offset = 0) => client.GET("/api/v1/purchase-orders", { ...options(), params: { query: { q, offset, limit: 50 } } }).then(value),
  purchaseOrder: (order_id: string) => client.GET("/api/v1/purchase-orders/{order_id}", { ...options(), params: { path: { order_id } } }).then(value),
  createPurchaseOrder: (body: Schemas["PurchaseOrderInput"], key: string) => client.POST("/api/v1/purchase-orders", { ...commandOptions(key), body }).then(value),
  closePurchaseOrder: (order_id: string, body: Schemas["PurchaseTransitionInput"], key: string) => client.POST("/api/v1/purchase-orders/{order_id}/close", { ...options(), params: { path: { order_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  purchaseReceipts: (q = "", offset = 0) => client.GET("/api/v1/purchase-receipts", { ...options(), params: { query: { q, offset, limit: 50 } } }).then(value),
  purchaseReceipt: (receipt_id: string) => client.GET("/api/v1/purchase-receipts/{receipt_id}", { ...options(), params: { path: { receipt_id } } }).then(value),
  createPurchaseReceipt: (body: Schemas["PurchaseReceiptInput"], key: string) => client.POST("/api/v1/purchase-receipts", { ...commandOptions(key), body }).then(value),
  voidPurchaseReceipt: (receipt_id: string, body: Schemas["PurchaseTransitionInput"], key: string) => client.POST("/api/v1/purchase-receipts/{receipt_id}/void", { ...options(), params: { path: { receipt_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  rawInventoryList: (cursor?: string) => client.GET("/api/v1/raw-inventory", { ...options(), params: { query: { ...(cursor ? { cursor } : {}), limit: 50 } } }).then(value),
  rawInventory: (material_id: string, cursor?: string) => client.GET("/api/v1/raw-inventory/{material_id}", { ...options(), params: { path: { material_id }, query: { ...(cursor ? { cursor } : {}), limit: 50 } } }).then(value),
  openRawInventory: (material_id: string, body: Schemas["InventoryQuantityInput"], key: string) => client.POST("/api/v1/raw-inventory/{material_id}/open", { ...options(), params: { path: { material_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  countRawInventory: (material_id: string, body: Schemas["InventoryCountInput"], key: string) => client.POST("/api/v1/raw-inventory/{material_id}/counts", { ...options(), params: { path: { material_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  issueRawInventory: (material_id: string, body: Schemas["RawIssueInput"], key: string) => client.POST("/api/v1/raw-inventory/{material_id}/issues", { ...options(), params: { path: { material_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  returnRawInventory: (issue_id: string, body: Schemas["RawIssueInput"], key: string) => client.POST("/api/v1/raw-inventory/entries/{issue_id}/returns", { ...options(), params: { path: { issue_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  inventoryList: (cursor?: string) => client.GET("/api/v1/inventory", { ...options(), params: { query: { ...(cursor ? { cursor } : {}), limit: 50 } } }).then(value),
  inventory: (material_id: string, cursor?: string) => client.GET("/api/v1/inventory/{material_id}", { ...options(), params: { path: { material_id }, query: { ...(cursor ? { cursor } : {}), limit: 50 } } }).then(value),
  inventoryPreview: (material_ids: string[]) => client.POST("/api/v1/inventory/preview", { ...options(), body: { material_ids } }).then(value),
  openInventory: (material_id: string, body: Schemas["InventoryQuantityInput"], key: string) => client.POST("/api/v1/inventory/{material_id}/open", { ...options(), params: { path: { material_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  receiveInventory: (material_id: string, body: Schemas["InventoryQuantityInput"], key: string) => client.POST("/api/v1/inventory/{material_id}/receipts", { ...options(), params: { path: { material_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  countInventory: (material_id: string, body: Schemas["InventoryCountInput"], key: string) => client.POST("/api/v1/inventory/{material_id}/counts", { ...options(), params: { path: { material_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  voidInventoryReceipt: (entry_id: string, reason: string, key: string) => client.POST("/api/v1/inventory/entries/{entry_id}/void", { ...options(), params: { path: { entry_id }, header: { "Idempotency-Key": key } }, body: { reason } }).then(value),
  inspectMaterialImport: (body: MaterialImportFile) => client.POST("/api/v1/materials/imports/inspect", { ...options(), signal: AbortSignal.timeout(45000), body }).then(value),
  previewMaterialImport: (body: MaterialImportInput) => client.POST("/api/v1/materials/imports/preview", { ...options(), signal: AbortSignal.timeout(45000), body }).then(value),
  confirmMaterialImport: (body: Schemas["MaterialImportConfirm"], key: string) => client.POST("/api/v1/materials/imports/confirm", { ...commandOptions(key), signal: AbortSignal.timeout(45000), body }).then(value),
  materials: (q = "", offset = 0, kind: "finished" | "raw" = "finished") => client.GET("/api/v1/materials", { ...options(), params: { query: { q, offset, kind, limit: 50 } } }).then(value),
  createMaterial: (body: MaterialInput, key: string) => client.POST("/api/v1/materials", { ...commandOptions(key), body }).then(value),
  updateMaterial: (material_id: string, body: Schemas["MaterialUpdate"], key: string) => client.POST("/api/v1/materials/{material_id}", { ...options(), params: { path: { material_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  materialCodes: (material_id?: string, customer_id?: string, customer_code?: string) => client.GET("/api/v1/material-codes", { ...options(), params: { query: { ...(material_id ? { material_id } : {}), ...(customer_id ? { customer_id } : {}), ...(customer_code !== undefined ? { customer_code } : {}) } } }).then(value),
  saveMaterialCode: (body: Schemas["MaterialCodeInput"], key: string) => client.POST("/api/v1/material-codes", { ...commandOptions(key), body }).then(value),
  linkOrderMaterials: (order_id: string, body: Schemas["OrderMaterialLinksInput"], key: string) => client.POST("/api/v1/orders/{order_id}/material-links", { ...options(), params: { path: { order_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  recordStatementSent: (statement_id: string, body: Schemas["SentInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/sent", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  recordStatementFeedback: (statement_id: string, body: Schemas["FeedbackInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/feedback", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  previewStatementReply: (statement_id: string, feedback_id: string, source?: { delivery_id: string; order_line_id: string }) =>
    client.GET("/api/v1/statements/{statement_id}/reply-preview", { ...options(), params: { path: { statement_id }, query: { feedback_id, ...(source && { delivery_id: source.delivery_id, order_line_id: source.order_line_id }) } } }).then(value),
  applyStatementReply: (statement_id: string, body: Schemas["ApplyStatementReplyInput"], key: string) =>
    client.POST("/api/v1/statements/{statement_id}/apply-reply", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  approveStatement: (statement_id: string, body: Schemas["ApproveInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/approve", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  reviewStatement: (statement_id: string, body: Schemas["ReviewInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/review", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  claimStatementReview: (statement_id: string, body: Schemas["ClaimReviewInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/claim-review", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  reserveStatementApproval: (statement_id: string, body: Schemas["ReserveInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/reserve", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  releaseStatementAllocation: (statement_id: string, body: Schemas["ReleaseInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/release", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  settleStatement: (statement_id: string, body: Schemas["SettleInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/settle", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  deferStatementApproval: (approval_id: string, body: Schemas["DeferInput"], key: string) => client.POST("/api/v1/statement-approvals/{approval_id}/defer", { ...options(), params: { path: { approval_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  correctStatementApproval: (approval_id: string, body: Schemas["CorrectApprovalInput"], key: string) => client.POST("/api/v1/statement-approvals/{approval_id}/correct", { ...options(), params: { path: { approval_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  correctStatementSettlement: (statement_id: string, body: Schemas["CorrectSettlementInput"], key: string) => client.POST("/api/v1/statements/{statement_id}/correct", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  previewStatementSettlement: (statement_id: string, body: Schemas["SettlementPreviewInput"]) => client.POST("/api/v1/statements/{statement_id}/settlement-preview", { ...options(), params: { path: { statement_id } }, body }).then(value),
  previewStatementDefer: (approval_id: string, body: Schemas["DeferPreviewInput"]) => client.POST("/api/v1/statement-approvals/{approval_id}/defer-preview", { ...options(), params: { path: { approval_id } }, body }).then(value),
  previewApprovalCorrection: (approval_id: string, body: Schemas["CorrectApprovalPreviewInput"]) => client.POST("/api/v1/statement-approvals/{approval_id}/correct-preview", { ...options(), params: { path: { approval_id } }, body }).then(value),
  previewSettlementCorrection: (statement_id: string, body: Schemas["CorrectSettlementPreviewInput"]) => client.POST("/api/v1/statements/{statement_id}/correction-preview", { ...options(), params: { path: { statement_id } }, body }).then(value),
  statementLifecycle: (statement_id: string) => client.GET("/api/v1/statements/{statement_id}/lifecycle", { ...options(), params: { path: { statement_id } } }).then(value),
  searchStatementTrace: (customer_id: string, search: { query: string } | { file_sha256: string }) =>
    client.GET("/api/v1/statement-trace", { ...options(), params: { query: { customer_id, ...search } } }).then(value),
  statementTrace: (customer_id: string, delivery_id: string, order_line_id: string) => client.GET("/api/v1/statement-trace/source", { ...options(), params: { query: { customer_id, delivery_id, order_line_id } } }).then(value),
  statementCheckContext: (statement_id: string, feedback_id: string) => client.GET("/api/v1/statements/{statement_id}/check-context", { ...options(), params: { path: { statement_id }, query: { feedback_id } } }).then(value),
  checkStatementReply: (statement_id: string, body: Schemas["StatementCheckInput"]) => client.POST("/api/v1/statements/{statement_id}/ai-check", { ...options(), signal: AbortSignal.timeout(55000), params: { path: { statement_id } }, body }).then(value),
  statementApprovals: (customer_id: string, cursor?: string) => client.GET("/api/v1/statement-approvals", { ...options(), params: { query: { customer_id, ...(cursor ? { cursor } : {}), limit: 50 } } }).then(value),
  statementReviews: (customer_id: string, cursor?: string) => client.GET("/api/v1/statement-reviews", { ...options(), params: { query: { customer_id, ...(cursor ? { cursor } : {}), limit: 50 } } }).then(value),
  archiveSettings: () => client.GET("/api/v1/archive-settings", options()).then(value),
  saveArchiveSettings: (body: Schemas["SaveArchiveSettings"], key: string) => client.POST("/api/v1/archive-settings", { ...commandOptions(key), body }).then(value),
  archiveSources: (kind: ArchiveSource["kind"], cursor?: string) => client.GET("/api/v1/archive-sources", { ...options(), params: { query: { kind, ...(cursor ? { cursor } : {}), limit: 25 } } }).then(value),
  previewArchive: (body: ArchivePreviewRequest) => client.POST("/api/v1/archives/preview", { ...options(), body }).then(value),
  createArchive: (body: Schemas["ArchiveCreateRequest"], key: string) => client.POST("/api/v1/archives", { ...commandOptions(key), signal: AbortSignal.timeout(30000), body }).then(value),
  archives: (cursor?: string) => client.GET("/api/v1/archives", { ...options(), params: { query: { ...(cursor ? { cursor } : {}) } } }).then(value),
  archive: (identifier: string) => client.GET("/api/v1/archives/{identifier}", { ...options(), params: { path: { identifier } } }).then(value),
  generateArchive: (identifier: string) => client.POST("/api/v1/archives/{identifier}/generate", { ...options(), signal: AbortSignal.timeout(60000), params: { path: { identifier } } }).then(value),
  downloadArchive: async (item: ArchiveBatch) => {
    const response = await fetch(`/api/v1/archives/${item.id}/file?historical=${!item.current}`, { ...options(), signal: AbortSignal.timeout(30000) });
    if (!response.ok) value({ response, error: await response.json() });
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a"); link.href = url;
    link.download = `工作文件-${item.id}${item.current ? "" : "-历史快照"}.zip`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 10000);
  },
  deliveryLayout: (locale: Locale = getLocale()) => client.GET("/api/v1/delivery-layout", { ...options(), params: { query: { locale } } }).then(value),
  saveDeliveryLayout: (body: Schemas["SaveDeliveryLayout"], key: string) => client.POST("/api/v1/delivery-layout", { ...commandOptions(key), body }).then(value),
  previewDeliveryLayout: async (delivery_id: string, config: DeliveryLayoutConfig, locale: Locale) => {
    const response = await fetch("/api/v1/delivery-layout/preview", { ...options(), method: "POST", headers: { ...options().headers, "Content-Type": "application/json" }, body: JSON.stringify({ delivery_id, config, locale }) });
    if (!response.ok) value({ response, error: await response.json() });
    return response.text();
  },
  statement: (statement_id: string) => client.GET("/api/v1/statements/{statement_id}", { ...options(), params: { path: { statement_id } } }).then(value),
  statements: (customer_id: string, cursor?: string) => client.GET("/api/v1/statements", { ...options(), params: { query: { customer_id, ...(cursor ? { cursor } : {}) } } }).then(value),
  statementCandidates: (customer_id: string, period_start: string, period_end: string, statement_id?: string, cursor?: string, currency: "CNY" | "USD" = "CNY") => client.GET("/api/v1/statement-candidates", { ...options(), params: { query: { customer_id, period_start, period_end, currency, ...(statement_id ? { statement_id } : {}), ...(cursor ? { cursor } : {}) } } }).then(value),
  createStatement: (body: StatementDraft, key: string) => client.POST("/api/v1/statements", { ...commandOptions(key), body }).then(value),
  saveStatement: (statement_id: string, body: Schemas["SaveDraftInput"], key: string, reopen = false) => reopen
    ? client.POST("/api/v1/statements/{statement_id}/reopen", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value)
    : client.POST("/api/v1/statements/{statement_id}/save", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  closeStatement: (statement_id: string, body: Schemas["AbandonDraftInput"], key: string, exported: boolean) => exported
    ? client.POST("/api/v1/statements/{statement_id}/void", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value)
    : client.POST("/api/v1/statements/{statement_id}/abandon", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  statementSettings: (customer_id: string) => client.GET("/api/v1/customers/{customer_id}/statement-settings", { ...options(), params: { path: { customer_id } } }).then(value),
  saveStatementSettings: (customer_id: string, body: Schemas["StatementSettingsInput"], key: string) => client.POST("/api/v1/customers/{customer_id}/statement-settings", { ...options(), params: { path: { customer_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  statementExports: (statement_id: string, cursor?: string) => client.GET("/api/v1/statements/{statement_id}/exports", { ...options(), params: { path: { statement_id }, query: { ...(cursor ? { cursor } : {}) } } }).then(value),
  createStatementExport: (statement_id: string, expected_version: number, template_id: StatementSettings["template_id"], key: string, locale: Locale, customer_template_id?: string | null) => client.POST("/api/v1/statements/{statement_id}/exports", { ...options(), params: { path: { statement_id }, header: { "Idempotency-Key": key } }, body: { expected_version, template_id, customer_template_id: customer_template_id ?? null, locale } }).then(value),
  statementTemplates: (customer_id: string, cursor?: string) => client.GET("/api/v1/customers/{customer_id}/statement-templates", { ...options(), params: { path: { customer_id }, query: { ...(cursor ? { cursor } : {}) } } }).then(value),
  statementTemplate: (customer_id: string, template_id: string) => client.GET("/api/v1/customers/{customer_id}/statement-templates/{template_id}", { ...options(), params: { path: { customer_id, template_id } } }).then(value),
  inspectStatementTemplate: (customer_id: string, body: Schemas["TemplateFileInput"]) => client.POST("/api/v1/customers/{customer_id}/statement-templates/inspect", { ...options(), params: { path: { customer_id } }, body }).then(value),
  previewStatementTemplate: (customer_id: string, body: Schemas["TemplatePreviewInput"]) => client.POST("/api/v1/customers/{customer_id}/statement-templates/preview", { ...options(), signal: AbortSignal.timeout(30000), params: { path: { customer_id } }, body }).then(value),
  importStatementTemplate: (customer_id: string, body: Schemas["TemplateImportInput"], key: string) => client.POST("/api/v1/customers/{customer_id}/statement-templates", { ...options(), params: { path: { customer_id }, header: { "Idempotency-Key": key } }, body }).then(value),
  generateStatementExport: (export_id: string) => client.POST("/api/v1/statement-exports/{export_id}/generate", { ...options(), signal: AbortSignal.timeout(30000), params: { path: { export_id } } }).then(value),
  downloadStatementExport: async (item: StatementExport) => {
    const response = await fetch(`/api/v1/statement-exports/${item.id}/file?historical=${!item.current}`, { ...options() });
    if (!response.ok) value({ response, error: await response.json() });
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a"); link.href = url;
    link.download = `Statement-${item.statement_status === "confirmed" ? "Final" : "Draft"}-v${item.statement_version}-${item.id}${item.current ? "" : "-Historical"}.xlsx`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 10000);
  },
  upload: async (file: File, key: string, purpose: "sales_order" | "purchase_order" = "sales_order") => {
    const mediaType = purpose === "purchase_order" && file.name.toLowerCase().endsWith(".xlsx") ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" : file.type;
    const response = await fetch(`/api/v1/sources?purpose=${purpose}`, { method: "POST", body: file, signal: AbortSignal.timeout(30000), headers: { "X-CSRF-Token": csrfToken, "Idempotency-Key": key, "X-Filename": encodeURIComponent(file.name), "Content-Type": mediaType } });
    const body = await response.json();
    return value<Schemas["SourceResult"]>({ response, ...(response.ok ? { data: body } : { error: body }) });
  },
  sources: (cursor?: string, purpose: "sales_order" | "purchase_order" = "sales_order") => client.GET("/api/v1/sources", { ...options(), params: { query: { ...(cursor ? { cursor } : {}), limit: 20, purpose } } }).then(value),
  source: (source_id: string) => client.GET("/api/v1/sources/{source_id}", { ...options(), params: { path: { source_id } } }).then(value),
  purchaseOrderBySource: (source_id: string) => client.GET("/api/v1/purchase-orders/by-source/{source_id}", { ...options(), params: { path: { source_id } } }).then(value),
  previewPurchaseSheet: (extraction_id: string, body: Schemas["PurchaseSheetMapping"]) => client.POST("/api/v1/extractions/{extraction_id}/purchase-preview", { ...options(), params: { path: { extraction_id } }, body }).then(value),
  extract: (source_id: string, key: string) => client.POST("/api/v1/sources/{source_id}/extractions", { ...commandOptions(key), signal: AbortSignal.timeout(110000), params: { path: { source_id }, header: { "Idempotency-Key": key } } }).then(value),
  extraction: (extraction_id: string) => client.GET("/api/v1/extractions/{extraction_id}", { ...options(), params: { path: { extraction_id } } }).then(value),
  shortClosures: (order_id: string) => client.GET("/api/v1/orders/{order_id}/short-closures", { ...options(), params: { path: { order_id } } }).then(value),
  shortClose: (order_id: string, body: Schemas["ShortClosureInput"], key: string) => client.POST("/api/v1/orders/{order_id}/short-closures", { ...options(), body, params: { path: { order_id }, header: { "Idempotency-Key": key } } }).then(value),
  customerReturns: (delivery_id: string) => client.GET("/api/v1/deliveries/{delivery_id}/returns", { ...options(), params: { path: { delivery_id } } }).then(value),
  customerReturn: (delivery_id: string, body: Schemas["CustomerReturnInput"], key: string) => client.POST("/api/v1/deliveries/{delivery_id}/returns", { ...options(), body, params: { path: { delivery_id }, header: { "Idempotency-Key": key } } }).then(value),
  replaceDelivery: (delivery_id: string, body: Schemas["ReplacementInput"], key: string) => client.POST("/api/v1/deliveries/{delivery_id}/replacements", { ...options(), body, params: { path: { delivery_id }, header: { "Idempotency-Key": key } } }).then(value),
  reverseFulfillment: (adjustment_id: string, body: Schemas["AdjustmentReason"], key: string) => client.POST("/api/v1/fulfillment-adjustments/{adjustment_id}/reverse", { ...options(), body, params: { path: { adjustment_id }, header: { "Idempotency-Key": key } } }).then(value),
  voidReplacement: (delivery_id: string, expected_version: number, reason: string, key: string) => client.POST("/api/v1/deliveries/{delivery_id}/void-replacement", { ...options(), params: { path: { delivery_id }, header: { "Idempotency-Key": key } }, body: { expected_version, reason } }).then(value),
  createDelivery: (body: DeliveryInput, key: string) => client.POST("/api/v1/deliveries", { ...commandOptions(key), body }).then(value),
  deliveries: (customer_id?: string, cursor?: string) => client.GET("/api/v1/deliveries", { ...options(), params: { query: { ...(customer_id ? { customer_id } : {}), ...(cursor ? { cursor } : {}), limit: 50 } } }).then(value),
  delivery: (delivery_id: string) => client.GET("/api/v1/deliveries/{delivery_id}", { ...options(), params: { path: { delivery_id } } }).then(value),
  voidDelivery: (delivery_id: string, expected_version: number, reason: string, key: string) => client.POST("/api/v1/deliveries/{delivery_id}/void", { ...options(), params: { path: { delivery_id }, header: { "Idempotency-Key": key } }, body: { expected_version, reason } }).then(value),
  session: () => client.GET("/api/v1/auth/session", options()).then(value),
  login: (username: string, password: string) => client.POST("/api/v1/auth/login", { ...options(), body: { username, password } }).then(value),
  logout: async () => {
    const result = await client.POST("/api/v1/auth/logout", options());
    if (!result.response.ok) value(result);
  },
  customers: () => client.GET("/api/v1/customers", options()).then(value),
  createCustomer: (full_name: string, key: string) => client.POST("/api/v1/customers", { ...commandOptions(key), body: { full_name } }).then(value),
  openLines: (customer_id?: string, cursor?: string, status: "active" | "all" | "deleted" = "active", due_filter: "all" | "overdue" | "today" | "next7" | "undated" = "all", sort: "newest" | "due_date" = "newest", as_of?: string, due_on?: string) => client.GET("/api/v1/orders/open-lines", {
    ...options(), params: { query: { ...(customer_id ? { customer_id } : {}), ...(cursor ? { cursor } : {}), status, limit: 50, due_filter, sort, ...(as_of ? { as_of } : {}), ...(due_on ? { due_on } : {}) } },
  }).then(value),
  detail: (order_id: string) => client.GET("/api/v1/orders/{order_id}", { ...options(), params: { path: { order_id } } }).then(value),
  preview: (body: OrderInput) => client.POST("/api/v1/orders/preview", { ...options(), body }).then(value),
  confirm: (body: OrderInput, key: string) => client.POST("/api/v1/orders", { ...commandOptions(key), body }).then(value),
  revise: (order_id: string, body: OrderInput, expected_version: number, reason: string, key: string) => client.POST("/api/v1/orders/{order_id}/revisions", {
    ...options(), params: { path: { order_id }, header: { "Idempotency-Key": key } }, body: { order: body, expected_version, reason },
  }).then(value),
  amendOrder: (order_id: string, body: Schemas["OrderAmendmentInput"], key: string) => client.POST("/api/v1/orders/{order_id}/amendments", {
    ...options(), params: { path: { order_id }, header: { "Idempotency-Key": key } }, body,
  }).then(value),
  changeStatus: (order_id: string, target: "active" | "deleted", expected_version: number, reason: string, key: string) => target === "deleted"
    ? client.POST("/api/v1/orders/{order_id}/delete", { ...options(), params: { path: { order_id }, header: { "Idempotency-Key": key } }, body: { expected_version, reason } }).then(value)
    : client.POST("/api/v1/orders/{order_id}/restore", { ...options(), params: { path: { order_id }, header: { "Idempotency-Key": key } }, body: { expected_version, reason } }).then(value),
  evidence: (revision_id: string) => client.GET("/api/v1/documents/{revision_id}", { ...options(), params: { path: { revision_id } } }).then(value),
};
