# Z Panel GOST 双 Jumphost 隧道设计

> 当前开发分支：`feature/gost-dual-endpoint-management`
> 当前范围：TCP 双端部署与基础端到端连通检查。仅修改 GitHub 开发分支，不连接生产服务器。

## 正确的双端角色与流量方向

- **A 端：GOST Server（监听端）**，从 Jumphosts 选择。A 端有两个 TCP 端口：隧道监听端口，以及供客户端访问的反向转发入口端口。
- **B 端：GOST Client（发起端）**，也从 Jumphosts 选择。B 主动连接 A，转发目标是 B 本机或 B 可访问的目标地址和端口。
- 数据路径：客户端 → A 的转发入口 → GOST 隧道 → B 的本地目标服务。
- A、B 必须是不同 Jumphost 记录；SSH 地址、SSH 端口、SSH 用户、SSH Key、主机指纹分别从各自记录读取。
- GOST 认证密钥与 SSH Key 分离，数据库 Fernet 加密；API 不返回明文。
- A 的隧道监听端口与客户端入口端口必须不同，且同一 A 机器上不可与其他隧道端口冲突。

## 当前已实现

1. 独立 `gost_tunnels` 数据表、CRUD API、A/B Jumphost 选择页面。
2. 显式点击“部署”后，通过 ARQ Worker 异步部署；保存配置不会触碰远端机器。
3. A 端先部署 GOST Server；B 端再部署 GOST Client，分别使用自己的 SSH Key 和已固定的 SSH 主机指纹。
4. 固定 GOST v3.3.3，按 amd64/arm64 下载并校验 SHA-256；使用独立 `/etc/zpanel-gost/` 配置、专属 systemd unit，不覆盖 sing-box 配置或服务。
5. 为每条隧道生成独立 CA/服务器证书；B 端校验 A 端证书；使用独立 GOST 认证密钥。
6. A 端 UFW 如处于 active：隧道监听端口仅允许 B 端 IP，客户端入口端口按配置开放。云厂商安全组仍需管理员单独设置。
7. 部署后检查 A/B systemd 服务、A 端监听端口，并从 A 端入口尝试建立到 B 端目标服务的 TCP 连接。
8. 提供停止、重启、卸载操作；卸载只清理本隧道专属 unit 和配置，不删除共用 GOST 二进制，不碰 sing-box。为避免误删其他服务依赖，UFW 规则保留。

## 当前边界与验收要求

- 当前只支持 TCP + TLS/WSS；UDP/Hysteria2 尚未实现。
- 部署成功表示基础 TCP 连接探测通过，不代表 VLESS Reality 等上层业务协议已完成测试。
- 部署依赖两端 Jumphost 状态为 online、SSH Key 可用且 SSH 主机指纹已固定。
- A 端云安全组应允许 B 的公网 IP 访问隧道监听端口；客户端入口端口只开放给实际需要访问的客户端来源。
- 若目标服务在 B 端未监听，部署会失败并尝试回滚本隧道专属服务；回滚不自动删除防火墙规则。
- 生产使用前仍需在隔离测试机上验证 TLS/WSS、端口策略、重启持久化、停止/卸载和多隧道端口隔离。
- 订阅接入未实现；不能仅凭 systemd active 就把隧道自动用于订阅。

---

# 旧版 Server → Jumphost 设计参考

> 以下章节仅记录旧版 Server → Jumphost 实现的背景与兼容约束，不代表新版双 Jumphost 页面已经实现远端部署。新版以本文顶部“双端模型”为准。

## 1. 目标

将现有“跳板机”能力扩展为两层独立功能：

1. **客户端接入层**：可选 Shadowsocks（沿用现有实现），客户端连接跳板机。
2. **服务器间传输层**：GOST 隧道负责跳板机与落地机之间的加密传输。
3. **落地代理层**：落地机继续运行 sing-box，提供 Hysteria2、VLESS Reality。

客户端入口地址由跳板机及其转发监听端口决定；UUID、密码、公钥、Reality 参数、Hysteria2 SNI 等身份参数仍由落地机决定。

## 2. 现有实现必须保留

当前分支已有以下能力，不应被 GOST 改造破坏：

- `Jumphost` 模型及 SSH 密钥管理。
- 跳板机上的 sing-box Shadowsocks 入站及用户密钥派生。
- 用户路由配置 `UserRoutingConfig.jumphost_id` / `jumphost_protocol`。
- Clash Meta 的 Shadowsocks / SSH `dialer-proxy` 链式代理。
- v2ray 订阅中可选附加 Shadowsocks 节点。
- MTProxy 安装、卸载及现有 MTProxy Relay。
- 已有 NAT VPS 字段、sing-box 配置和订阅生成行为。

**重要：**旧的“用户级代理链”与新的“服务器级 GOST 隧道”是不同功能。不能把 `UserRoutingConfig` 改造成落地机隧道绑定，也不能让 GOST 的开关隐式控制 Shadowsocks。

## 3. 目标拓扑

### 3.1 客户端接入

客户端可以直接连接跳板机的 Shadowsocks 节点；此功能可独立启用或关闭。

### 3.2 落地机中转

当落地机绑定跳板机且隧道健康时，订阅使用跳板机的协议转发入口：

- Hysteria2：跳板机的 UDP 转发地址/端口。
- VLESS Reality：跳板机的 TCP 转发地址/端口。

落地机原有 sing-box 监听端口和协议身份参数不变。跳板机只负责入口和转发，不替代落地机的 sing-box。

### 3.3 连接方向

每条服务器绑定允许选择：

- `auto`：优先按可达性检测选择连接方向。
- `forward`：跳板机主动连接落地机。
- `reverse`：落地机主动连接跳板机，适合 NAT 落地机主动出站建立隧道。

NAT 落地机的默认推荐方向是 `reverse`，因为它不要求落地机额外开放一个可被跳板机主动访问的 GOST 服务端口。普通公网 VPS 可选择 `forward`。自动模式必须通过真实连接检测确认，不能仅根据 NAT 标记推断隧道可用。

## 4. GOST 传输协议原则

采用 GOST v3，配置生成必须基于官方 v3 文档，并固定经过验证的版本，不能直接跟随不固定的 latest。

- VLESS Reality 是 TCP 服务，使用 TCP 类型的加密隧道传输。
- Hysteria2 是 UDP/QUIC 服务，必须使用支持 UDP 转发的数据通道。
- GOST Relay 协议本身不加密，必须与 TLS、WSS、QUIC 等加密数据通道组合。
- 不能把“UDP 数据可被封装进可靠流”误认为原生 UDP 透明转发。UDP-over-stream 可能引入队头阻塞和延迟变化。
- Hysteria2 的 GOST 转发必须单独做端到端测试（握手、双向数据、长连接、丢包和重连）；未验证前不得在 UI 标记为可用，也不得自动把订阅切换到该入口。

官方参考：
- https://v3.gost.run/en/tutorials/protocols/relay/
- https://v3.gost.run/en/tutorials/protocols/tls/
- https://v3.gost.run/en/tutorials/protocols/quic/
- https://v3.gost.run/en/tutorials/port-forwarding/
- https://v3.gost.run/en/tutorials/reverse-proxy-tunnel/

## 5. 建议的数据模型

新增独立的服务器-跳板机绑定/隧道实体（建议表名 `server_jumphost_tunnels`），不要把隧道状态字段直接塞入旧的用户路由配置。

建议字段：

- `id`
- `server_id`：唯一绑定的落地机
- `jumphost_id`：所选跳板机
- `enabled`：是否启用该中转路径
- `connection_mode`：`auto|forward|reverse`
- `tcp_transport`、`udp_transport`：分别记录 TCP 与 UDP 隧道传输类型
- `tcp_relay_port`、`udp_relay_port`：跳板机侧供客户端访问的 TCP/UDP 转发入口端口
- `tcp_tunnel_port`、`udp_tunnel_port`：落地机主动连接跳板机时使用的 GOST 加密传输监听端口；与客户端入口端口分开
- `status`、`status_message`、`last_health_check`
- 隧道认证凭据（加密存储；响应 API 不返回明文）
- 创建/更新时间

通过唯一约束确保一台落地机同一时间只有一条活动绑定。端口分配需检查跳板机维度的 TCP/UDP 冲突。

## 6. 订阅生成规则

对每台在线落地机分别判断：

1. 未绑定跳板机或隧道关闭：继续使用现有 NAT 公网地址/映射端口或普通 VPS 直连地址。
2. 已绑定且隧道健康：使用跳板机公网地址和该协议的转发入口端口。
3. 隧道正在建立、离线或异常：该落地机对应协议不生成跳板机入口，管理界面显示原因；不得静默把订阅地址改回落地机地址。
4. Hysteria2 的密码和 SNI 仍取落地机/用户配置；SNI 不得改成跳板机域名。
5. VLESS Reality 的 UUID、公钥、Short ID、ServerName 仍取落地机/用户配置。
6. Hysteria2 与 VLESS Reality 独立处理。UDP 隧道不可用不应影响 TCP Reality，反之亦然。
7. v2rayN/v2rayNG 与 Clash Meta 必须使用相同的路径选择规则。

## 7. 部署与运维流程

GOST 隧道部署应通过现有 SSH 密钥和 ARQ worker 异步执行：

1. 保存配置只更新数据库，不立即修改远端机器。
2. 管理员明确点击“建立/同步隧道”后，worker 才部署或更新 GOST。
3. 分别生成跳板机端和落地机端配置，写入独立目录与 systemd unit，不覆盖 sing-box 配置或服务。
4. 配置写入后先执行 GOST 配置校验，再重启对应 GOST unit。
5. 完成双向端口探测后更新隧道状态。
6. 停止/删除隧道只清理 Z Panel 创建的 GOST unit 和专属配置，不碰 sing-box、SSH、MTProxy 或用户数据。
7. 提供日志、状态检测、重连策略和明确的错误信息。

## 8. 前端规划

### 跳板机页面

跳板机页面保留原有 SSH、Shadowsocks、MTProxy 管理；GOST 隧道第一版管理入口放在落地机列表中，按落地机选择跳板机并管理绑定。后续可再增加跳板机维度的汇总视图。

原有 SSH、Shadowsocks、MTProxy 功能继续保留。

### 落地机编辑页面

当前开发分支已在服务器列表增加独立的 GOST 隧道面板，支持创建/更新绑定、选择跳板机、配置 TCP/UDP 端口与协议开关、保存、部署/同步、停止、重启、卸载和删除，并展示 TCP/UDP 健康状态。当前 UI 仅开放已实现的 reverse + TLS/QUIC 组合；保存只写数据库，部署操作需显式触发。该 UI 尚未进行前端构建和浏览器交互验收。

后续仍可增加“中转路径”设置：

- 不使用跳板机（默认，兼容现有服务器）。
- 选择跳板机。
- 连接方向：自动 / 正向 / 反向。
- TCP Reality 与 UDP Hysteria2 分别启用转发。
- 分别显示跳板机入口端口、隧道状态。
- 明确提示：保存仅保存配置；建立/同步隧道需显式操作。

## 9. 分阶段实施与验收

### 阶段一：数据模型与只读 API
新增迁移、绑定关系、响应/请求 schema 和端口冲突校验；不自动部署远端 GOST。

### 阶段二：GOST 配置与部署
固定 GOST 版本；实现双端配置生成、systemd 生命周期、配置校验、日志与健康检查。

当前开发分支已完成阶段二的第一轮代码：
- 固定 GOST v3.3.3，并按 Linux amd64/arm64 下载官方发行包、校验 SHA-256。
- 为每条绑定生成跳板机端与落地机端独立配置，使用独立的 `zpanel-gost-<UUID>.service`、`/etc/zpanel-gost/` 路径和 `/usr/local/bin/zpanel-gost`，不覆盖系统 GOST 或 sing-box。
- 为每条隧道生成专属 CA/服务器证书，落地机启用证书校验；认证密钥使用 Fernet 存储，部署配置文件限制为 root 可读。
- 通过 ARQ Worker 和显式 `POST /api/server-tunnels/{id}/sync` 触发双端部署；先启动跳板机监听，再启动落地机反向隧道。
- 当前仅实现 `reverse` 模式；`auto` 和 `forward` 会明确拒绝，不会假装部署成功。
- 当前部署状态只标记为 `deployed`，不代表 TCP/UDP 端到端健康；订阅接入必须等待独立健康检查与真实协议测试。
- 已新增 `POST /api/server-tunnels/{id}/stop`、`restart`、`uninstall` 三个异步生命周期接口；删除绑定前必须先完成远端卸载并达到 `uninstalled` 状态。
- 停止只停止该隧道的 systemd unit；重启会检查 unit 是否恢复 active；卸载只移除该隧道的 unit、配置和证书文件。
- 卸载时保留多个隧道共用的 GOST 二进制，以及可能由管理员预先创建的防火墙规则，避免误删其他服务依赖。
- 已新增 `tcp_health_status`、`udp_health_status` 字段，并由现有每分钟 ARQ 健康检查任务定期巡检已部署隧道。
- TCP 检查跳板机与落地机 GOST unit、跳板机 TCP 隧道/转发监听端口，以及落地机到跳板机的 ESTABLISHED TCP 反向连接；状态 `connected` 仅代表隧道 TCP 连接和监听存在，不代表 VLESS Reality 握手或代理流量已端到端成功。
- 新增独立 UDP 探测入口 `udp_probe_port`，由部署任务在跳板机 UDP 端口池（20000–29999）中自动分配，并与同一跳板机现有 UDP relay/tunnel/probe 端口避让冲突。
- 落地机部署每隧道独立的 loopback-only UDP echo helper 和 systemd unit；只绑定 `127.0.0.1`，只回显带有 Z Panel 探测前缀且长度受限的数据报。
- 启用 UDP 探测时，跳板机和落地机都需要 Python 3；部署前会检查依赖，缺少时明确失败，不会自动安装系统软件。
- 落地机 GOST 在现有 UDP 加密隧道上增加独立 RUDP 反向服务，目标指向落地机 loopback echo helper；跳板机侧反向入口也只绑定 loopback，不对公网开放。
- 健康任务从跳板机本机向 loopback 探测入口发送随机 nonce，并要求收到完全相同的回包；该探测覆盖 GOST UDP/QUIC/DTLS 通道、RUDP 转发及落地机 echo helper，不向真实 Hysteria2 端口发送测试包。
- UDP 检查只有在两端 GOST unit、跳板机 UDP tunnel/relay/probe 监听、落地机 echo unit 和 nonce 回环全部成功时才记为 `ok`；否则为 `failed`。TCP 状态仍为 `connected/failed/disabled`，UDP 为 `ok/failed/disabled`。
- UDP echo helper 使用独立 Z Panel systemd unit；停止、重启、卸载隧道时仅管理本隧道对应 helper，不影响其他服务。卸载会清理该隧道 helper 文件和 unit。
- 尚未完成真实服务器上的 GOST 3.3.3 配置验收及 UDP/QUIC/DTLS 回环实测；当前代码和测试尚未运行，不能将其视为已验证部署。

### 阶段三：订阅接入
将健康的跳板机转发端口用于 Clash Meta 和 v2ray 系列订阅；保留直连回退规则，但隧道异常时不得静默回退。

### 阶段四：验证
至少验证：
- 普通 VPS 正向隧道。
- NAT VPS 反向隧道。
- VLESS Reality TCP 端到端。
- Hysteria2 UDP/QUIC 端到端。
- 断线重连与重启持久化。
- 多台落地机共享一台跳板机时端口隔离。
- 旧 Shadowsocks 用户级代理链、MTProxy Relay 和现有订阅无回归。

在阶段四全部通过之前，不把 GOST 隧道标记为生产可用。
