import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import api from './client'

export interface GostTunnel {
  id: string
  name: string
  endpoint_a_jumphost_id: string
  endpoint_b_jumphost_id: string
  tcp_enabled: boolean
  tcp_transport: 'tls' | 'wss'
  tcp_listen_port: number
  tcp_forward_port: number
  udp_enabled: boolean
  udp_forward_port: number | null
  udp_probe_port: number | null
  udp_target_port: number | null
  tcp_health_status: string
  udp_health_status: string
  target_host: string
  target_port: number
  auth_secret_configured: boolean
  status: string
  status_message: string | null
  created_at: string
  updated_at: string | null
}

export interface GostTunnelPayload {
  name: string
  endpoint_a_jumphost_id: string
  endpoint_b_jumphost_id: string
  tcp_enabled: boolean
  tcp_transport: 'tls' | 'wss'
  tcp_listen_port: number
  tcp_forward_port: number
  udp_enabled: boolean
  udp_forward_port?: number | null
  udp_probe_port?: number | null
  udp_target_port?: number | null
  target_host: string
  target_port: number
  auth_secret?: string
}

const key = ['gost-tunnels']

export function useGostTunnels() {
  return useQuery({
    queryKey: key,
    queryFn: async () => {
      const { data } = await api.get('/gost-tunnels')
      return data as GostTunnel[]
    },
    refetchInterval: 15000,
  })
}

export function useSaveGostTunnel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, ...body }: GostTunnelPayload & { id?: string }) => {
      const { data } = id
        ? await api.patch(`/gost-tunnels/${id}`, body)
        : await api.post('/gost-tunnels', body)
      return data as GostTunnel
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  })
}

export interface GostTunnelCheckResult {
  ok: boolean
  mode: 'preflight-read-only' | 'live-end-to-end-test'
  checks: { name: string; endpoint: string; status: 'pass' | 'warn' | 'fail'; detail: string }[]
  tcp_health_status?: string
  udp_health_status?: string
}

export function usePreflightGostTunnel() {
  return useMutation({
    mutationFn: async (id: string) => {
      const { data } = await api.post('/gost-tunnels/' + id + '/preflight')
      return data as GostTunnelCheckResult
    },
  })
}

export function useTestGostTunnel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const { data } = await api.post('/gost-tunnels/' + id + '/test')
      return data as GostTunnelCheckResult
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  })
}

export function useDeployGostTunnel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const { data } = await api.post('/gost-tunnels/' + id + '/deploy')
      return data
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  })
}

export function useManageGostTunnel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, action }: { id: string; action: 'stop' | 'restart' | 'uninstall' }) => {
      const { data } = await api.post('/gost-tunnels/' + id + '/' + action)
      return data
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  })
}

export function useDeleteGostTunnel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      const { data } = await api.delete(`/gost-tunnels/${id}`)
      return data
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  })
}
