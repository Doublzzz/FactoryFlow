# Privacy and snapshot scope / 隐私与快照范围

## Query scope / 查询范围

晨报会把有权查看的订单行、客户、成品余额和各期未收金额交给所选客户端。客户回复试算会处理原话和相关送货明细。临时原话只在本机后端计算，FF 不把它记为客户回信。客户端仍可能留存输入输出或传给外部服务。手机确认使用独立配对的订单和回信凭据，保管在客户端，不能粘贴到聊天、工单或仓库。

The briefing shares authorized order lines, customer identifiers, finished-goods balances and outstanding amounts with the configured client. An unsaved reply estimate sends the text to the local backend in a read-only calculation request. It creates no customer evidence. The client can still retain or forward both the input and the answer. Keep chat-order and reply credentials separate and local, outside prompts, support requests and version control.

## Optional MCP data flow / 可选 MCP 数据流

The core offline application stores data locally and does not require cloud AI. Enabling the separate MCP adapter gives the configured client the results of authorized queries. Whether that client forwards data to cloud AI depends on the user's chosen client/service; FactoryFlow's local-storage claim does not make that external processing offline. Use a dedicated viewer and keep credentials outside the repository. Synthetic-only write trials require a separate explicit operator configuration; a `synthetic` label alone does not prove isolation.

核心离线应用默认本机运行，不依赖云端 AI。启用可选 MCP 后，授权查询结果会交给所选客户端；是否进一步发送到云端 AI 由该客户端/服务决定，不属于“离线处理”的承诺。使用专用只读账号，凭据不入库；写入试验另需显式配置的合成环境 operator，标签不代替数据隔离。

The public history starts from a reviewed source snapshot. Later candidates are assembled on that public baseline; they do not inherit the development repository's old commits or internal context records. Downloadable application-source ZIPs contain no Git metadata.

Included: application source, migrations, generated API contracts, locked dependency manifests, synthetic tests, generic operating documentation, licensed UI font resources, and explicitly synthetic demo assets.

Excluded: private agent configuration, runtime/database/object directories, account configuration, credentials, customer originals/templates, machine-specific paths, private handoffs/knowledge mirrors, historical private logs/screenshots, installed toolchains/dependencies, offline installers and the original development repository's Git history. Public engineering notes and explicitly synthetic README screenshots are included; no development commits are included.

All purchase-order samples are fictional and visibly marked SYNTHETIC. Contact domains use `.example`; addresses are explicitly fictional. Prices and identifiers are invented for arithmetic and UI scenarios. Synthetic test passwords are not runtime credentials and must never be used for deployment.

PDF metadata uses generic project labels; files contain no signatures, bank accounts, actual phone numbers or private attachments. The project uses the [MIT License](../LICENSE). The UI font retains its adjacent SIL Open Font License, and dependencies retain their own licenses; see [third-party materials](../THIRD-PARTY-NOTICES.md).

Private visibility limits access; it is not a substitute for reviewing every future change. Do not commit generated runtime files, uploads or confidential evidence. This review is scoped to the selected snapshot and does not establish that other repositories or their old histories have been sanitized.

## Optional page AI and original intake / 页内 AI 与原件收取

The optional page check sends the selected saved customer-reply text and its bounded related statement facts to the configured provider. It does not read attachments. No key/network is required for core business or local OCR. Saving a key alone does not call the provider; an actual check can incur provider charges. Desktop MCP clients have separate accounts, keys and billing, and can forward query results to their chosen AI service.

Portable API keys and MCP account credentials are plaintext under the local private data area. Generated client JSON contains paths rather than passwords/keys; protect the referenced credential files and never share a used data directory. Business backups exclude these local AI/MCP secrets: configure them again after restore or moving to a new machine. A clean distributable contains no account, order or API key.

Original intake writes the supplied document and recognition candidates to FF through a separate synthetic operator connector. It is not a read tool and does not confirm an order. Only verified isolated synthetic data is authorized for these connector trials; the synthetic checkbox is a declaration, not a technical proof of isolation. The adapter connects only to explicit IPv4 loopback and creates no public/LAN service. A mobile route additionally depends on the chosen client's handling of attachments and a running connected computer.

页内只发送人选定的回复文字和相关对账事实，附件未读；客户端的数据处理和费用另算。Key/本地 MCP 凭据以明文保存在私有数据区，不入源码、不分享用过的数据目录。恢复后重新配置。收单会保存原件和识别候选，止于待确认；独立合成 operator、只读 viewer 和最终人工确认各有边界。
