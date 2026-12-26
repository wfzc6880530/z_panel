# GOST A/B 双跳板隧道设计

## TCP + UDP 双协议复用

- A 端为 GOST Server / Tunnel listener；B 端为 GOST Client / initiator。
- A、B 分别选择 Jumphost，并使用各自 SSH Key、SSH 端口、用户名和已固定 SSH host key。
- A 的 TLS/WSS Tunnel listener 是共享承载通道；B 主动建立连接。
- TCP 业务由 RTCP 反向转发；UDP 业务由 RUDP 反向转发。
- TCP 和 UDP 复用同一条经过认证的 GOST Tunnel 连接。
- UDP RUDP listener 启用 keepalive，并配置 60 秒 TTL。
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
