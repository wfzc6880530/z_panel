# GOST A/B 双跳板隧道设计

## TCP + UDP 双协议复用

- A 端为 GOST Server / Tunnel listener；B 端为 GOST Client / initiator。
- A、B 分别选择 Jumphost，并使用各自 SSH Key、SSH 端口、用户名和已固定 SSH host key。
- A 的 TLS/WSS Tunnel listener 是共享承载通道；B 主动建立连接。
- TCP 业务由 RTCP 反向转发；UDP 业务由 RUDP 反向转发。
- TCP 和 UDP 复用同一条经过认证的 GOST Tunnel 连接。
- UDP RUDP listener 配置 60 秒 TTL，避免空闲会话过早失效。
- A 的 TCP 隧道承载端口仅允许 B 的公网 IP；TCP/UDP 业务入口按需要开放。云安全组仍需单独配置。
- UDP 健康检查使用 B 端 loopback UDP echo 服务，经 A 端 loopback-only RUDP probe 入口做数据报往返验证。
- 每条隧道使用独立 GOST 配置、systemd unit、证书和认证密钥；不覆盖 sing-box 或系统 GOST。
- 保存配置不会连接远端机器；只有显式部署才会 SSH 部署。

## UDP 传输语义

UDP 业务通过 GOST RUDP 封装在 TLS/WSS 的 TCP 数据通道中（UDP-over-stream）。它不是原生 UDP/QUIC 承载，可能有 TCP 队头阻塞及额外延迟。后续若增加 QUIC 承载，需单独验证 GOST Tunnel handler、QUIC listener/dialer、证书校验、NAT/防火墙和 UDP 数据报行为。

## 当前范围

- 支持 TCP + UDP 服务共用 TLS/WSS Tunnel；TCP、UDP 可分别启用。
- UDP 入口端口、目标端口、探测端口分别配置。
- UDP 探测是 loopback echo 数据报往返，不等于 Hysteria2 完整握手。
- 尚未实现订阅自动接入、Hysteria2 配置自动改写或原生 QUIC/UDP 承载。
- 部署失败只清理本隧道 Z Panel 专属服务和文件，不修改 sing-box；防火墙规则不自动回收。


## 部署前预检查与部署后真实测试

- `POST /api/gost-tunnels/{id}/preflight`：只读 SSH 检查 A/B 的私钥文件、固定主机指纹连接、Linux 架构、部署依赖、A 端端口绑定冲突、B 端到 A 的路由以及 B 端 TCP 目标服务。不会安装 GOST、写文件、改防火墙或重启服务。
- UDP 目标服务不支持通用无副作用探测；预检查只验证目标 DNS，不向业务 UDP 端口发送任意数据。云安全组/外部防火墙作为人工确认警告。
- `POST /api/gost-tunnels/{id}/test`：仅对已部署隧道运行真实探测，检查 B 端 GOST Client、A 端监听端口、TCP 入口连接，以及 UDP 随机数据报经 RUDP 到 B 端 loopback echo 后返回的往返结果。
- TCP 测试是端口级连接测试，不发送应用层业务数据；UDP 测试验证数据报往返，不等同于 Hysteria2 完整握手或实际用户流量验收。


## UI 操作顺序

1. 保存隧道配置。
2. 点击“部署前检查”。只有只读检查返回无失败项后，当前页面才会启用“部署”按钮；刷新页面后需重新检查。
3. 检查通过后再明确点击“部署”，此时才会安装专属 GOST 服务、写入配置并按现有部署流程处理防火墙。
4. 部署状态变为 deployed 后，点击“真实测试”执行 TCP/UDP 实际探测。
5. 预检查和真实测试结果在页面上逐项显示；预检查通过不代表云安全组已放行，云安全组仍需人工确认。
