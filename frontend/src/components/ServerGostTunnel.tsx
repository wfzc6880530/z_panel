import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, CheckCircle2, Circle, RefreshCw, Shield, Square, Trash2, Unplug } from 'lucide-react'
import { useJumphosts } from '@/api/jumphosts'
import {
  ServerJumphostTunnel,
  ServerJumphostTunnelPayload,
  useCreateServerTunnel,
  useDeleteServerTunnel,
  useRestartServerTunnel,
  useServerTunnels,
  useStopServerTunnel,
  useSyncServerTunnel,
  useUninstallServerTunnel,
  useUpdateServerTunnel,
} from '@/api/server-tunnels'
import { Server } from '@/api/servers'
import { toast } from '@/components/Toaster'

type FormState = {
  jumphost_id: string
  enabled: boolean
  vless_reality_enabled: boolean
  hysteria2_enabled: boolean
  tcp_relay_port: number
  tcp_tunnel_port: number
  udp_relay_port: number
  udp_tunnel_port: number
  auth_secret: string
}

const statusClass = (status: string) => {
  if (['connected', 'ok', 'uninstalled'].includes(status)) return 'text-emerald-400'
  if (['failed', 'degraded', 'error'].includes(status)) return 'text-red-400'
  if (['disabled', 'unknown'].includes(status)) return 'text-muted-foreground'
  return 'text-amber-400'
}

function HealthValue({ label, value }: { label: string; value: string }) {
  return <div className="flex items-center justify-between text-xs"><span className="text-muted-foreground">{label}</span><span className={`font-medium ${statusClass(value)}`}>{value}</span></div>
}

export default function ServerGostTunnel({ server }: { server: Server }) {
  const { data: tunnels } = useServerTunnels()
  const { data: jumphosts } = useJumphosts()
  const createTunnel = useCreateServerTunnel()
  const updateTunnel = useUpdateServerTunnel()
  const syncTunnel = useSyncServerTunnel()
  const stopTunnel = useStopServerTunnel()
  const restartTunnel = useRestartServerTunnel()
  const uninstallTunnel = useUninstallServerTunnel()
  const deleteTunnel = useDeleteServerTunnel()

  const tunnel = useMemo(
    () => tunnels?.find(item => item.server_id === server.id),
    [tunnels, server.id],
  )
  const [expanded, setExpanded] = useState(false)
  const [form, setForm] = useState<FormState>({
    jumphost_id: '', enabled: true,
    vless_reality_enabled: server.vless_reality_enabled,
    hysteria2_enabled: server.hysteria2_enabled,
    tcp_relay_port: 24002, tcp_tunnel_port: 24001,
    udp_relay_port: 25002, udp_tunnel_port: 25001,
    auth_secret: '',
  })

  useEffect(() => {
    if (!tunnel) return
    setForm({
      jumphost_id: tunnel.jumphost_id,
      enabled: tunnel.enabled,
      vless_reality_enabled: tunnel.vless_reality_enabled,
      hysteria2_enabled: tunnel.hysteria2_enabled,
      tcp_relay_port: tunnel.tcp_relay_port ?? 24002,
      tcp_tunnel_port: tunnel.tcp_tunnel_port ?? 24001,
      udp_relay_port: tunnel.udp_relay_port ?? 25002,
      udp_tunnel_port: tunnel.udp_tunnel_port ?? 25001,
      auth_secret: '',
    })
  }, [tunnel?.id, tunnel?.updated_at])

  const busy = createTunnel.isPending || updateTunnel.isPending || syncTunnel.isPending ||
    stopTunnel.isPending || restartTunnel.isPending || uninstallTunnel.isPending || deleteTunnel.isPending

  const save = async () => {
    if (!form.jumphost_id) {
      toast({ title: '请选择跳板机', variant: 'destructive' })
      return
    }
    if (!form.vless_reality_enabled && !form.hysteria2_enabled) {
      toast({ title: '至少启用一种转发协议', variant: 'destructive' })
      return
    }
    const payload: ServerJumphostTunnelPayload = {
      jumphost_id: form.jumphost_id,
      enabled: form.enabled,
      connection_mode: 'reverse',
      tcp_transport: 'tls',
      udp_transport: 'quic',
      vless_reality_enabled: form.vless_reality_enabled,
      hysteria2_enabled: form.hysteria2_enabled,
      tcp_relay_port: form.vless_reality_enabled ? form.tcp_relay_port : null,
      tcp_tunnel_port: form.vless_reality_enabled ? form.tcp_tunnel_port : null,
      udp_relay_port: form.hysteria2_enabled ? form.udp_relay_port : null,
      udp_tunnel_port: form.hysteria2_enabled ? form.udp_tunnel_port : null,
    }
    if (form.auth_secret.trim()) payload.auth_secret = form.auth_secret.trim()
    try {
      if (tunnel) await updateTunnel.mutateAsync({ id: tunnel.id, ...payload })
      else await createTunnel.mutateAsync({ server_id: server.id, ...payload })
      setForm(current => ({ ...current, auth_secret: '' }))
      toast({ title: 'GOST 隧道配置已保存', description: '保存不会修改远端服务器；需要手动点击“部署/同步”。' })
    } catch (err: any) {
      toast({ title: '保存失败', description: err.response?.data?.detail || '请检查端口和跳板机配置', variant: 'destructive' })
    }
  }

  const runAction = async (action: 'sync' | 'stop' | 'restart' | 'uninstall' | 'delete') => {
    if (!tunnel) return
    try {
      if (action === 'sync') await syncTunnel.mutateAsync(tunnel.id)
      if (action === 'stop') await stopTunnel.mutateAsync(tunnel.id)
      if (action === 'restart') await restartTunnel.mutateAsync(tunnel.id)
      if (action === 'uninstall') await uninstallTunnel.mutateAsync(tunnel.id)
      if (action === 'delete') await deleteTunnel.mutateAsync(tunnel.id)
      toast({ title: action === 'sync' ? '部署任务已排队' : `GOST ${action} 任务已排队` })
    } catch (err: any) {
      toast({ title: '操作失败', description: err.response?.data?.detail || '请求未能完成', variant: 'destructive' })
    }
  }

  const confirmAction = (action: 'uninstall' | 'delete') => {
    const message = action === 'uninstall'
      ? '将在跳板机和落地机卸载此隧道专属 GOST 服务及配置。共享 GOST 二进制和防火墙规则会保留。继续？'
      : '仅在远端卸载状态完成后才能删除数据库绑定。确定删除？'
    if (window.confirm(message)) void runAction(action)
  }

  return (
    <div className="rounded-lg border border-border/60 bg-card/30 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button onClick={() => setExpanded(v => !v)} className="flex items-center gap-2 text-sm font-medium hover:text-primary">
          <Shield className="h-4 w-4 text-sky-400" />
          GOST 跳板隧道
          {tunnel && <span className={`text-xs ${statusClass(tunnel.status)}`}>{tunnel.status}</span>}
          <span className="text-xs text-muted-foreground">{expanded ? '收起' : '配置 / 状态'}</span>
        </button>
        {tunnel && (
          <div className="flex flex-wrap gap-1.5">
            <button onClick={() => void runAction('sync')} disabled={busy || !tunnel.enabled || !tunnel.auth_secret_configured} className="btn-primary text-xs px-2.5 py-1 disabled:opacity-40">部署 / 同步</button>
            <button onClick={() => void runAction('stop')} disabled={busy} className="btn-ghost text-xs px-2.5 py-1 disabled:opacity-40"><Square className="inline h-3 w-3 mr-1" />停止</button>
            <button onClick={() => void runAction('restart')} disabled={busy} className="btn-ghost text-xs px-2.5 py-1 disabled:opacity-40"><RefreshCw className="inline h-3 w-3 mr-1" />重启</button>
            <button onClick={() => confirmAction('uninstall')} disabled={busy} className="btn-ghost text-xs px-2.5 py-1 text-amber-400 disabled:opacity-40"><Unplug className="inline h-3 w-3 mr-1" />卸载</button>
            <button onClick={() => confirmAction('delete')} disabled={busy || !['unconfigured', 'uninstalled'].includes(tunnel.status)} className="btn-ghost text-xs px-2.5 py-1 text-red-400 disabled:opacity-40"><Trash2 className="inline h-3 w-3 mr-1" />删除</button>
          </div>
        )}
      </div>

      {expanded && (
        <div className="mt-3 space-y-3">
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-muted-foreground">选择跳板机</label>
              <select className="input-glass" value={form.jumphost_id} onChange={e => setForm({ ...form, jumphost_id: e.target.value })}>
                <option value="">请选择跳板机</option>
                {jumphosts?.map(item => <option key={item.id} value={item.id}>{item.name} — {item.ip}</option>)}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-muted-foreground">隧道认证密钥（至少 16 位）</label>
              <input type="password" autoComplete="new-password" className="input-glass font-mono" value={form.auth_secret} onChange={e => setForm({ ...form, auth_secret: e.target.value })} placeholder={tunnel?.auth_secret_configured ? '已配置，留空表示不修改' : '请设置独立随机密钥'} />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-4 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" checked={form.enabled} onChange={e => setForm({ ...form, enabled: e.target.checked })} />启用 GOST 隧道</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={form.vless_reality_enabled} onChange={e => setForm({ ...form, vless_reality_enabled: e.target.checked })} disabled={!server.vless_reality_enabled} />TCP / VLESS Reality</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={form.hysteria2_enabled} onChange={e => setForm({ ...form, hysteria2_enabled: e.target.checked })} disabled={!server.hysteria2_enabled} />UDP / Hysteria2</label>
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            {form.vless_reality_enabled && <>
              <div><label className="mb-1 block text-xs text-muted-foreground">TCP 隧道监听端口（跳板机）</label><input type="number" min="1" max="65535" className="input-glass" value={form.tcp_tunnel_port} onChange={e => setForm({ ...form, tcp_tunnel_port: +e.target.value })} /></div>
              <div><label className="mb-1 block text-xs text-muted-foreground">TCP 客户端转发入口端口（跳板机）</label><input type="number" min="1" max="65535" className="input-glass" value={form.tcp_relay_port} onChange={e => setForm({ ...form, tcp_relay_port: +e.target.value })} /></div>
            </>}
            {form.hysteria2_enabled && <>
              <div><label className="mb-1 block text-xs text-muted-foreground">UDP 隧道监听端口（跳板机）</label><input type="number" min="1" max="65535" className="input-glass" value={form.udp_tunnel_port} onChange={e => setForm({ ...form, udp_tunnel_port: +e.target.value })} /></div>
              <div><label className="mb-1 block text-xs text-muted-foreground">UDP 客户端转发入口端口（跳板机）</label><input type="number" min="1" max="65535" className="input-glass" value={form.udp_relay_port} onChange={e => setForm({ ...form, udp_relay_port: +e.target.value })} /></div>
            </>}
          </div>

          {tunnel && (
            <div className="rounded-md border border-border/50 p-3 space-y-2">
              <div className="flex items-center justify-between"><span className="text-xs font-semibold">隧道健康状态</span><span className="text-[11px] text-muted-foreground">{tunnel.last_health_check ? new Date(tunnel.last_health_check).toLocaleString() : '尚无巡检记录'}</span></div>
              <HealthValue label="TCP" value={tunnel.tcp_health_status} />
              <HealthValue label="UDP 数据报回环" value={tunnel.udp_health_status} />
              {tunnel.status_message && <p className="text-xs text-muted-foreground whitespace-pre-wrap break-words">{tunnel.status_message}</p>}
              {tunnel.udp_health_status === 'ok' && <p className="text-[11px] text-emerald-400 flex items-center gap-1"><CheckCircle2 className="h-3 w-3" />UDP 随机数据报已完成双向回显测试；这不等同于真实 Hysteria2 客户端握手验收。</p>}
              {tunnel.udp_health_status === 'failed' && <p className="text-[11px] text-red-400 flex items-center gap-1"><AlertTriangle className="h-3 w-3" />UDP 回环测试失败，请检查隧道配置、端口和远端日志。</p>}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/40 pt-3">
            <p className="text-[11px] text-muted-foreground">当前仅支持 reverse + TLS/QUIC。保存只写入面板数据库；只有点击部署/同步才会通过 SSH 修改两端 GOST 专属服务。</p>
            <button onClick={() => void save()} disabled={busy || !form.jumphost_id} className="btn-primary text-xs px-3 py-1.5">保存隧道配置</button>
          </div>
          {!tunnel && <p className="text-xs text-muted-foreground">此服务器尚未绑定 GOST 跳板隧道。创建后可单独部署，不影响现有 sing-box、Shadowsocks 和 MTProxy。</p>}
        </div>
      )}
    </div>
  )
}
