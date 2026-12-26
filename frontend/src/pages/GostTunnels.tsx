import { useMemo, useState } from 'react'
import { ArrowDownUp, Plus, Save, Trash2, ShieldCheck, Server } from 'lucide-react'
import { useJumphosts } from '@/api/jumphosts'
import { useGostTunnels, useSaveGostTunnel, useDeleteGostTunnel, useDeployGostTunnel, useManageGostTunnel, usePreflightGostTunnel, useTestGostTunnel, type GostTunnel, type GostTunnelPayload, type GostTunnelCheckResult } from '@/api/gost-tunnels'
import { toast } from '@/components/Toaster'

const emptyForm = {
  name: '',
  endpoint_a_jumphost_id: '',
  endpoint_b_jumphost_id: '',
  tcp_enabled: true,
  tcp_transport: 'tls' as 'tls' | 'wss',
  tcp_listen_port: 24001,
  tcp_forward_port: 24002,
  udp_enabled: false,
  udp_forward_port: 24003,
  udp_probe_port: 24004,
  udp_target_port: 443,
  target_host: '127.0.0.1',
  target_port: 443,
  auth_secret: '',
}

export default function GostTunnels() {
  const { data: hosts, isLoading: hostsLoading } = useJumphosts()
  const { data: tunnels, isLoading } = useGostTunnels()
  const saveTunnel = useSaveGostTunnel()
  const deleteTunnel = useDeleteGostTunnel()
  const deployTunnel = useDeployGostTunnel()
  const manageTunnel = useManageGostTunnel()
  const preflightTunnel = usePreflightGostTunnel()
  const testTunnel = useTestGostTunnel()
  const [checkResults, setCheckResults] = useState<Record<string, GostTunnelCheckResult>>({})
  const [editing, setEditing] = useState<GostTunnel | null>(null)
  const [form, setForm] = useState(emptyForm)
  const onlineHosts = useMemo(() => (hosts || []).filter(h => h.status === 'online'), [hosts])

  const startCreate = () => {
    setEditing(null)
    setForm({ ...emptyForm })
  }
  const startEdit = (t: GostTunnel) => {
    setEditing(t)
    setForm({
      name: t.name,
      endpoint_a_jumphost_id: t.endpoint_a_jumphost_id,
      endpoint_b_jumphost_id: t.endpoint_b_jumphost_id,
      tcp_enabled: t.tcp_enabled,
      tcp_transport: t.tcp_transport,
      tcp_listen_port: t.tcp_listen_port,
      tcp_forward_port: t.tcp_forward_port,
      udp_enabled: t.udp_enabled,
      udp_forward_port: t.udp_forward_port || 24003,
      udp_probe_port: t.udp_probe_port || 24004,
      udp_target_port: t.udp_target_port || t.target_port,
      target_host: t.target_host,
      target_port: t.target_port,
      auth_secret: '',
    })
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.endpoint_a_jumphost_id || !form.endpoint_b_jumphost_id) {
      toast({ title: '请选择 A、B 两端机器', variant: 'destructive' })
      return
    }
    if (form.endpoint_a_jumphost_id === form.endpoint_b_jumphost_id) {
      toast({ title: 'A 端和 B 端不能是同一台机器', variant: 'destructive' })
      return
    }
    if (form.tcp_enabled && form.tcp_listen_port === form.tcp_forward_port) {
      toast({ title: 'A 端隧道监听端口与转发入口端口必须不同', variant: 'destructive' })
      return
    }
    if (!form.tcp_enabled && !form.udp_enabled) {
      toast({ title: 'TCP 和 UDP 至少启用一种', variant: 'destructive' })
      return
    }
    if (form.udp_enabled && form.udp_forward_port === form.udp_probe_port) {
      toast({ title: 'UDP 转发入口与探测端口必须不同', variant: 'destructive' })
      return
    }
    if (!editing && form.auth_secret.trim().length < 16) {
      toast({ title: '首次创建请设置至少 16 位 GOST 认证密钥', variant: 'destructive' })
      return
    }
    const payload: GostTunnelPayload = {
      name: form.name.trim(),
      endpoint_a_jumphost_id: form.endpoint_a_jumphost_id,
      endpoint_b_jumphost_id: form.endpoint_b_jumphost_id,
      tcp_enabled: form.tcp_enabled,
      tcp_transport: form.tcp_transport,
      tcp_listen_port: Number(form.tcp_listen_port),
      tcp_forward_port: Number(form.tcp_forward_port),
      udp_enabled: form.udp_enabled,
      udp_forward_port: form.udp_enabled ? Number(form.udp_forward_port) : null,
      udp_probe_port: form.udp_enabled ? Number(form.udp_probe_port) : null,
      udp_target_port: form.udp_enabled ? Number(form.udp_target_port) : null,
      target_host: form.target_host.trim(),
      target_port: Number(form.target_port),
    }
    if (form.auth_secret.trim()) payload.auth_secret = form.auth_secret.trim()
    try {
      await saveTunnel.mutateAsync({ ...payload, ...(editing ? { id: editing.id } : {}) })
      toast({ title: 'GOST 双端配置已保存', description: '仅保存面板配置，不会登录或修改 A/B 端机器。' })
      setEditing(null)
      setForm({ ...emptyForm })
    } catch (err: any) {
      toast({ title: '保存失败', description: err.response?.data?.detail || '请检查配置和端口占用', variant: 'destructive' })
    }
  }

  const deploy = async (t: GostTunnel) => {
    if (!window.confirm('确认在 A（' + hostName(t.endpoint_a_jumphost_id) + '）和 B（' + hostName(t.endpoint_b_jumphost_id) + '）两端部署 GOST 吗？这会安装专属 GOST 服务并在 A 端开放配置的 TCP/UDP 入口端口。')) return
    try {
      await deployTunnel.mutateAsync(t.id)
      toast({ title: 'GOST 部署任务已排队', description: '先部署 A 端 Server，再部署 B 端 Client。' })
    } catch (err: any) {
      toast({ title: '部署任务提交失败', description: err.response?.data?.detail || '请检查两端状态、SSH Key 和主机指纹', variant: 'destructive' })
    }
  }

  const preflight = async (t: GostTunnel) => {
    try {
      const result = await preflightTunnel.mutateAsync(t.id)
      setCheckResults(prev => ({ ...prev, [t.id]: result }))
      toast({ title: result.ok ? '预检查完成' : '预检查发现问题', description: result.ok ? '没有发现阻止部署的检查项；请留意警告。' : '请先处理失败项，再进行部署。', variant: result.ok ? 'default' : 'destructive' })
    } catch (err: any) {
      toast({ title: '预检查失败', description: err.response?.data?.detail || '无法完成双端只读检查', variant: 'destructive' })
    }
  }

  const liveTest = async (t: GostTunnel) => {
    try {
      const result = await testTunnel.mutateAsync(t.id)
      setCheckResults(prev => ({ ...prev, [t.id]: result }))
      toast({ title: result.ok ? '双端真实测试通过' : '双端真实测试未通过', description: result.ok ? 'TCP/UDP 已启用协议的端到端探测通过。' : '请查看测试明细和服务状态。', variant: result.ok ? 'default' : 'destructive' })
    } catch (err: any) {
      toast({ title: '真实测试失败', description: err.response?.data?.detail || '无法完成端到端探测', variant: 'destructive' })
    }
  }

  const manage = async (t: GostTunnel, action: 'stop' | 'restart' | 'uninstall') => {
    const labels = { stop: '停止', restart: '重启', uninstall: '卸载' }
    if (!window.confirm('确认' + labels[action] + '隧道“' + t.name + '”在 A、B 两端的 GOST 服务吗？卸载只清理本隧道专属文件和服务，不会删除防火墙规则。')) return
    try {
      await manageTunnel.mutateAsync({ id: t.id, action })
      toast({ title: 'GOST ' + labels[action] + '任务已排队' })
    } catch (err: any) {
      toast({ title: '操作提交失败', description: err.response?.data?.detail || '请检查隧道状态和两端 SSH 连通性', variant: 'destructive' })
    }
  }

  const remove = async (t: GostTunnel) => {
    if (!window.confirm(`确定删除隧道配置“${t.name}”吗？`)) return
    try {
      await deleteTunnel.mutateAsync(t.id)
      if (editing?.id === t.id) startCreate()
      toast({ title: '配置已删除' })
    } catch (err: any) {
      toast({ title: '删除失败', description: err.response?.data?.detail || '只有未部署或已卸载的配置可以删除', variant: 'destructive' })
    }
  }

  const hostName = (id: string) => hosts?.find(h => h.id === id)?.name || id
  const hostAddress = (id: string) => hosts?.find(h => h.id === id)?.ip || ''

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold">GOST 双端隧道</h1>
          <p className="text-sm text-muted-foreground mt-1">A、B 两端都从 Jumphosts 选择；机器登记与隧道关系分开管理。</p>
        </div>
        <button onClick={startCreate} className="btn-primary flex items-center gap-2"><Plus className="w-4 h-4" />新建隧道</button>
      </div>

      <div className="rounded-xl border border-sky-500/20 bg-sky-500/5 p-4 text-sm space-y-1">
        <div className="flex items-center gap-2 font-semibold"><ShieldCheck className="w-4 h-4 text-sky-400" />TCP + UDP 双协议隧道</div>
        <p className="text-muted-foreground">TCP 和 UDP 业务复用同一条经过认证的 TLS/WSS GOST Tunnel；TCP 使用 RTCP，UDP 使用 RUDP，并将 RUDP 会话 TTL 设为 60 秒。保存配置不会修改远端机器，只有点击“部署”才会通过 A、B 各自 SSH Key 部署。A 端隧道承载端口仅建议允许 B 的公网 IP；TCP/UDP 业务入口按客户端来源限制。UDP 探测会通过独立的 loopback echo 服务验证数据报往返。云厂商安全组仍需单独配置。</p>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-5 gap-6">
        <section className="xl:col-span-3 space-y-3">
          <h2 className="font-semibold">已配置隧道</h2>
          {isLoading ? <p className="text-sm text-muted-foreground">正在加载…</p> : tunnels?.length ? tunnels.map(t => (
            <div key={t.id} className="glass rounded-xl p-4 space-y-3">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="font-semibold">{t.name}</div>
                  <div className="text-xs text-muted-foreground mt-1">状态：{t.status} · {t.auth_secret_configured ? '认证密钥已设置' : '未设置认证密钥'}</div>
                </div>
                <div className="flex flex-wrap gap-2">
                  {['draft', 'error', 'uninstalled'].includes(t.status) && <button onClick={() => preflight(t)} disabled={preflightTunnel.isPending} className="btn-ghost text-xs">部署前检查</button>}
                  {['draft', 'error', 'uninstalled'].includes(t.status) && <button onClick={() => deploy(t)} disabled={!t.auth_secret_configured || deployTunnel.isPending || checkResults[t.id]?.mode !== 'preflight-read-only' || !checkResults[t.id]?.ok} className="btn-ghost text-xs">{checkResults[t.id]?.mode === 'preflight-read-only' && checkResults[t.id]?.ok ? '部署' : '先检查再部署'}</button>}
                  {t.status === 'deployed' && <button onClick={() => liveTest(t)} disabled={testTunnel.isPending} className="btn-ghost text-xs">真实测试</button>}
                  {t.status === 'deployed' && <button onClick={() => manage(t, 'stop')} disabled={manageTunnel.isPending} className="btn-ghost text-xs">停止</button>}
                  {['deployed', 'stopped', 'error'].includes(t.status) && <button onClick={() => manage(t, 'restart')} disabled={manageTunnel.isPending} className="btn-ghost text-xs">重启</button>}
                  {['deployed', 'stopped', 'error'].includes(t.status) && <button onClick={() => manage(t, 'uninstall')} disabled={manageTunnel.isPending} className="btn-ghost text-xs text-red-400">卸载</button>}
                  <button onClick={() => startEdit(t)} disabled={!['draft', 'error', 'uninstalled'].includes(t.status)} className="btn-ghost text-xs">编辑</button>
                  <button onClick={() => remove(t)} disabled={!['draft', 'uninstalled'].includes(t.status)} className="btn-ghost text-xs text-red-400"><Trash2 className="w-3.5 h-3.5" /></button>
                </div>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-sm">
                <div className="rounded-lg border border-border/60 p-3">
                  <div className="text-xs text-muted-foreground mb-1">A 端 · GOST Server / 监听端</div>
                  <div className="font-medium">{hostName(t.endpoint_a_jumphost_id)}</div>
                  <div className="font-mono text-xs text-muted-foreground">{hostAddress(t.endpoint_a_jumphost_id)}</div>
                  <div className="mt-2 text-xs">隧道承载：TCP {t.tcp_listen_port}（TLS/WSS）</div>
                  {t.tcp_enabled && <div className="text-xs">TCP 客户端入口：{t.tcp_forward_port}</div>}
                  {t.udp_enabled && <div className="text-xs">UDP 客户端入口：{t.udp_forward_port} · UDP 健康：{t.udp_health_status}</div>}
                </div>
                <div className="rounded-lg border border-border/60 p-3">
                  <div className="text-xs text-muted-foreground mb-1">B 端 · GOST Client / 发起端</div>
                  <div className="font-medium">{hostName(t.endpoint_b_jumphost_id)}</div>
                  <div className="font-mono text-xs text-muted-foreground">{hostAddress(t.endpoint_b_jumphost_id)}</div>
                  {t.tcp_enabled && <div className="mt-2 text-xs">TCP 目标：{t.target_host}:{t.target_port}</div>}
                  {t.udp_enabled && <div className="text-xs">UDP 目标：{t.target_host}:{t.udp_target_port}</div>}
                  <div className="text-xs">TCP 健康：{t.tcp_health_status}</div>
                </div>
              </div>
              {checkResults[t.id] && <div className="rounded-lg border border-border/60 p-3 space-y-2">
                <div className="text-xs font-semibold">{checkResults[t.id].mode === 'preflight-read-only' ? '最近一次部署前只读检查' : '最近一次双端真实测试'} · {checkResults[t.id].ok ? '通过' : '存在失败项'}</div>
                {checkResults[t.id].checks.map((item, index) => <div key={index} className="text-xs flex items-start gap-2">
                  <span className={item.status === 'pass' ? 'text-emerald-500' : item.status === 'warn' ? 'text-amber-500' : 'text-red-500'}>{item.status === 'pass' ? '✓' : item.status === 'warn' ? '!' : '×'}</span>
                  <div><span className="font-medium">{item.endpoint} · {item.name}</span><div className="text-muted-foreground break-all">{item.detail}</div></div>
                </div>)}
              </div>}
              {t.status_message && <p className="text-xs text-muted-foreground">{t.status_message}</p>}
            </div>
          )) : <div className="glass rounded-xl p-8 text-center text-sm text-muted-foreground">尚未创建 GOST 隧道配置</div>}
        </section>

        <section className="xl:col-span-2 glass rounded-xl p-5 h-fit">
          <h2 className="font-semibold mb-4">{editing ? '编辑双端隧道' : '创建双端隧道'}</h2>
          <form onSubmit={submit} className="space-y-3">
            <div>
              <label className="block text-xs text-muted-foreground mb-1">隧道名称</label>
              <input className="input-glass" required value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="例如：东京 → 新加坡" />
            </div>
            <div className="rounded-lg border border-sky-500/20 p-3 space-y-2">
              <div className="text-sm font-semibold flex items-center gap-2"><Server className="w-4 h-4" />A 端 · GOST Server（监听端）</div>
              <label className="block text-xs text-muted-foreground">从 Jumphosts 选择 A 端机器</label>
              <select className="input-glass" required value={form.endpoint_a_jumphost_id} onChange={e => setForm({ ...form, endpoint_a_jumphost_id: e.target.value })}>
                <option value="">选择 A 端机器…</option>
                {onlineHosts.map(h => <option key={h.id} value={h.id}>{h.name} · {h.ip} · {h.status}</option>)}
              </select>
              <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.tcp_enabled} onChange={e => setForm({ ...form, tcp_enabled: e.target.checked })} />启用 TCP 转发</label>
              <div>
                <label className="block text-xs text-muted-foreground mb-1">隧道承载方式（TCP TLS/WSS；UDP 业务也复用此通道）</label>
                <select className="input-glass" value={form.tcp_transport} onChange={e => setForm({ ...form, tcp_transport: e.target.value as 'tls' | 'wss' })}>
                  <option value="tls">TLS</option>
                  <option value="wss">WSS（WebSocket over TLS）</option>
                </select>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div><label className="block text-xs text-muted-foreground mb-1">TCP 隧道监听端口（A）</label><input type="number" min="1" max="65535" className="input-glass" value={form.tcp_listen_port} onChange={e => setForm({ ...form, tcp_listen_port: +e.target.value })} /></div>
                <div><label className="block text-xs text-muted-foreground mb-1">TCP 客户端转发入口端口（A）</label><input type="number" min="1" max="65535" className="input-glass" value={form.tcp_forward_port} onChange={e => setForm({ ...form, tcp_forward_port: +e.target.value })} /></div>
              </div>
            </div>
            <div className="rounded-lg border border-emerald-500/20 p-3 space-y-2">
              <div className="text-sm font-semibold flex items-center gap-2"><ArrowDownUp className="w-4 h-4" />B 端 · GOST Client（发起端）</div>
              <label className="block text-xs text-muted-foreground">从 Jumphosts 选择 B 端机器</label>
              <select className="input-glass" required value={form.endpoint_b_jumphost_id} onChange={e => setForm({ ...form, endpoint_b_jumphost_id: e.target.value })}>
                <option value="">选择 B 端机器…</option>
                {onlineHosts.filter(h => h.id !== form.endpoint_a_jumphost_id).map(h => <option key={h.id} value={h.id}>{h.name} · {h.ip} · {h.status}</option>)}
              </select>
              <div className="grid grid-cols-2 gap-2">
                <div><label className="block text-xs text-muted-foreground mb-1">B 端目标地址（TCP/UDP 共用）</label><input className="input-glass font-mono" value={form.target_host} onChange={e => setForm({ ...form, target_host: e.target.value })} /></div>
                <div><label className="block text-xs text-muted-foreground mb-1">B 端 TCP 目标端口</label><input type="number" min="1" max="65535" className="input-glass" value={form.target_port} onChange={e => setForm({ ...form, target_port: +e.target.value })} /></div>
              </div>
              <div className="rounded-lg border border-amber-500/20 p-3 space-y-2">
                <label className="flex items-center gap-2 text-sm font-semibold"><input type="checkbox" checked={form.udp_enabled} onChange={e => setForm({ ...form, udp_enabled: e.target.checked })} />启用 UDP 转发（RUDP）</label>
                {form.udp_enabled && <>
                  <div className="grid grid-cols-2 gap-2">
                    <div><label className="block text-xs text-muted-foreground mb-1">A 端 UDP 客户端入口</label><input type="number" min="1" max="65535" className="input-glass" value={form.udp_forward_port} onChange={e => setForm({ ...form, udp_forward_port: +e.target.value })} /></div>
                    <div><label className="block text-xs text-muted-foreground mb-1">B 端 UDP 目标端口</label><input type="number" min="1" max="65535" className="input-glass" value={form.udp_target_port} onChange={e => setForm({ ...form, udp_target_port: +e.target.value })} /></div>
                  </div>
                  <div><label className="block text-xs text-muted-foreground mb-1">UDP 探测端口（A 端 loopback，仅内部使用）</label><input type="number" min="1" max="65535" className="input-glass" value={form.udp_probe_port} onChange={e => setForm({ ...form, udp_probe_port: +e.target.value })} /></div>
                  <p className="text-[11px] text-muted-foreground">UDP 数据报经 RUDP 封装后复用 TLS/WSS TCP 通道；这不是原生 UDP/QUIC 传输。</p>
                </>}
              </div>
            </div>
            <div>
              <label className="block text-xs text-muted-foreground mb-1">GOST 隧道认证密钥（至少 16 位）</label>
              <input type="password" autoComplete="new-password" className="input-glass font-mono" value={form.auth_secret} onChange={e => setForm({ ...form, auth_secret: e.target.value })} placeholder={editing ? '留空表示不更换' : '设置独立于 SSH Key 的密钥'} />
              <p className="text-[11px] text-muted-foreground mt-1">A/B 的 SSH Key 来自各自 Jumphost 登记信息；这里仅用于 GOST 隧道认证。</p>
            </div>
            <div className="flex gap-2 pt-2">
              <button type="submit" disabled={saveTunnel.isPending || hostsLoading} className="btn-primary flex-1 flex items-center justify-center gap-2"><Save className="w-4 h-4" />{saveTunnel.isPending ? '保存中…' : '保存配置'}</button>
              <button type="button" onClick={startCreate} className="btn-ghost">重置</button>
            </div>
          </form>
        </section>
      </div>
    </div>
  )
}
