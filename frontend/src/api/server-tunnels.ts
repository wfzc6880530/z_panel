import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import api from './client'

export interface ServerJumphostTunnel {
  id: string
  server_id: string
  jumphost_id: string
  enabled: boolean
  connection_mode: 'reverse' | 'forward' | 'auto'
  tcp_transport: 'tls' | 'wss'
  udp_transport: 'quic' | 'dtls'
  vless_reality_enabled: boolean
  hysteria2_enabled: boolean
  tcp_relay_port: number | null
  udp_relay_port: number | null
  tcp_tunnel_port: number | null
  udp_tunnel_port: number | null
  udp_probe_port: number | null
  auth_secret_configured: boolean
  status: string
  status_message: string | null
  tcp_health_status: string
  udp_health_status: string
  last_health_check: string | null
  created_at: string
  updated_at: string | null
}

export interface ServerJumphostTunnelPayload {
  server_id?: string
  jumphost_id?: string
  enabled?: boolean
  connection_mode?: 'reverse' | 'forward' | 'auto'
  tcp_transport?: 'tls' | 'wss'
  udp_transport?: 'quic' | 'dtls'
  vless_reality_enabled?: boolean
  hysteria2_enabled?: boolean
  tcp_relay_port?: number | null
  udp_relay_port?: number | null
  tcp_tunnel_port?: number | null
  udp_tunnel_port?: number | null
  udp_probe_port?: number | null
  auth_secret?: string
}

const invalidate = (qc: ReturnType<typeof useQueryClient>) => {
  qc.invalidateQueries({ queryKey: ['server-tunnels'] })
}

export function useServerTunnels() {
  return useQuery({
    queryKey: ['server-tunnels'],
    queryFn: async () => {
      const { data } = await api.get('/server-tunnels')
      return data as ServerJumphostTunnel[]
    },
    refetchInterval: 10000,
  })
}

export function useCreateServerTunnel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: ServerJumphostTunnelPayload) => {
      const { data } = await api.post('/server-tunnels', body)
      return data as ServerJumphostTunnel
    },
    onSuccess: () => invalidate(qc),
  })
}

export function useUpdateServerTunnel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, ...body }: ServerJumphostTunnelPayload & { id: string }) => {
      const { data } = await api.patch(`/server-tunnels/${id}`, body)
      return data as ServerJumphostTunnel
    },
    onSuccess: () => invalidate(qc),
  })
}

function useTunnelAction(action: 'sync' | 'stop' | 'restart' | 'uninstall') {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const { data } = await api.post(`/server-tunnels/${id}/${action}`)
      return data
    },
    onSuccess: () => invalidate(qc),
  })
}

export const useSyncServerTunnel = () => useTunnelAction('sync')
export const useStopServerTunnel = () => useTunnelAction('stop')
export const useRestartServerTunnel = () => useTunnelAction('restart')
export const useUninstallServerTunnel = () => useTunnelAction('uninstall')

export function useDeleteServerTunnel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const { data } = await api.delete(`/server-tunnels/${id}`)
      return data
    },
    onSuccess: () => invalidate(qc),
  })
}
