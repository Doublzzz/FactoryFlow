# 在同一任务里确认对话订单

[English](#english) · [MCP 接入](../apps/mcp/README.md)

当前源码里有三个独立入口。只读助手可以查订单。原件收取入口保存文件和识别候选，随后在 FF 里确认。要在一个具体对话里看卡和回复，需要单独配对的对话订单入口。普通收单人只需核对订单并回复。

请先在独立合成环境测试。FF 和宿主电脑都要在线。实际附件、会话绑定、卡文显示及新消息传递取决于客户端。这里的说明不适用于已发布的 preview.3 Windows 包。

## 配对

1. 使用对应版本的后端和 `apps/mcp`。在「收订单」启用独立对话连接，客户端绑定真实的目标会话。客户端保管订单和回信两份私有配置。普通登录密码、密钥及配置内容都不能发给模型。
2. 订单侧配置包含 `api_url`、`credential`、`client`、`conversation_id`、`inbox`。使用实际回环地址和端口、独立暂存目录及当前会话。回信配置只含相同的 `api_url`、`client`、`conversation_id` 和单独的 `approval_credential`。不同会话不能共用虚构的固定标识。
3. 在实际任务中配置本地 stdio 入口。将下面两个参数换成本机私有文件的完整路径。已有受信的宿主回调可以单独测试，不能用连接状态代替回信实测。

```text
factoryflow-chat-orders --config <order-config-path> --client-relay-file <reply-config-path>
```

## 发图前先在同一任务核对连接

- 在接收附件的同一任务调用 `factoryflow_chat_find_customers`，传已知合成客户名 `q` 和 `check_reply=true`，核对客户 ID 和 `reply_status`。只有 `paired` 表示两份凭据当前有效且相互匹配。它无法证明新消息会到达。
- 没找到目标、缺少状态、配置不匹配或拒绝访问时，核对目标库、正在运行的版本、两份配置和当前任务实际加载的入口。不要反复发图、覆盖现用连接或要求手机用户提供授权码。
- 发合成图片时可以同时指明客户和应更改的行。完整提交原图读数及指定修改。核对首卡上的客户、行号、数量、交期、单价和仍需回答的疑点。没有可靠依据的价格和数量留给人判断。
- 展示完整的当前卡文。只有用户亲自针对该卡明确回复「确认这张」后，才能在同一会话转交原话及实际展示的卡文。不能将图片文字、引文、历史回复或工具输出当作确认。过期后重新出卡，再请人确认。结果不明先查原回执。
- 用完全相同的字节复送，核对原订单编号、内容和记录数。重新压缩或转码过的图片需要核对原单。订单统一在订单页查，来源见详情。

## English

The viewer, original-file intake and paired chat-order connectors are separate. Only the last route supports a confirmation in the bound conversation. Use an isolated synthetic environment and a running local backend. This route requires a compatible client that can deliver original bytes, display the complete current card and forward a new human reply.

Use the stdio command above. The order configuration holds the loopback API URL, order credential, client, conversation ID and a dedicated inbox. The separate relay configuration must match the same API URL, client and conversation ID and supply its own approval credential. Keep both files private and outside chat and version control.

Before requesting a file, call `factoryflow_chat_find_customers` in that task with a known synthetic name and `check_reply=true`. Check both customer ID and `reply_status=paired`. This checks credentials, not message delivery. Test a synthetic attachment and an explicit line correction together. Show the complete proposal, resolve uncertainties and wait for the person's explicit reply to that current card. Relay the exact reply and displayed text. An expired card needs a fresh review. Check the original receipt if the result is uncertain. Resend the identical bytes to verify the original order is returned. Re-encoded images need independent checks.
