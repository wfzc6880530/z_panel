"""Pydantic request/response schemas."""
import re
import uuid
import ipaddress
from datetime import datetime
from typing import Optional, List, Any
from pydantic import BaseModel, Field, field_validator


# Auth
class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=1, max_length=255)

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


# Cloudflare Config
class CloudflareConfigCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    api_token: str = Field(..., min_length=1)
    zone_id: str = Field(..., min_length=1, max_length=255)
    base_domain: str = Field(..., min_length=1, max_length=255)

class CloudflareConfigResponse(BaseModel):
    id: uuid.UUID
    name: str
    zone_id: str
    base_domain: str
    created_at: datetime

    class Config:
        from_attributes = True


# SSH Keys
class SSHKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    private_key_path: str = Field(..., min_length=1, max_length=512)

class SSHKeyResponse(BaseModel):
    id: uuid.UUID
    name: str
    private_key_path: str
    fingerprint: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


_IP_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")
_DOMAIN_RE = re.compile(r"^[a-zA-Z0-9]([a-zA-Z0-9\-]*[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9\-]*[a-zA-Z0-9])?)*$")


def _validate_ip(v: str) -> str:
    if not _IP_RE.match(v):
        raise ValueError("Must be a valid IPv4 address")
    parts = v.split(".")
    if any(int(p) > 255 for p in parts):
        raise ValueError("Each octet must be 0-255")
    return v


def _validate_domain(v: str) -> str:
    if not _DOMAIN_RE.match(v) or len(v) > 255:
        raise ValueError("Must be a valid domain name (letters, digits, hyphens, dots)")
    return v


def _validate_public_host(v: Optional[str]) -> Optional[str]:
    if v is None or not v.strip():
        return None

    v = v.strip()
    try:
        address = ipaddress.ip_address(v)
    except ValueError:
        if re.fullmatch(r"[0-9.]+", v):
            raise ValueError("Invalid IPv4 address")
        return _validate_domain(v)

    if address.version != 4:
        raise ValueError("NAT public host currently supports IPv4 or domain names only")
    return v


# Servers
class ServerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    ip: str
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_user: str = Field(default="root", min_length=1, max_length=255)
    ssh_key_id: uuid.UUID
    cf_config_id: uuid.UUID
    nat_enabled: bool = False
    public_host: Optional[str] = None
    hysteria2_enabled: bool = True
    hysteria2_port: int = Field(default=443, ge=1, le=65535)
    hysteria2_public_port: Optional[int] = Field(default=None, ge=1, le=65535)
    vless_reality_enabled: bool = True
    vless_reality_public_port: Optional[int] = Field(default=None, ge=1, le=65535)
    reality_port: int = Field(default=443, ge=1, le=65535)
    reality_dest: str = "dl.google.com:443"
    reality_server_name: str = "dl.google.com"
    subdomain_prefix: Optional[str] = Field(default=None, max_length=50)
    install_mtproxy: bool = False
    mtproxy_port: int = Field(default=443, ge=1, le=65535)
    mtproxy_tls_domain: str = "www.google.com"

    @field_validator("ip")
    @classmethod
    def validate_ip(cls, v: str) -> str:
        return _validate_ip(v)

    @field_validator("mtproxy_tls_domain")
    @classmethod
    def validate_tls_domain(cls, v: str) -> str:
        return _validate_domain(v)

    @field_validator("public_host")
    @classmethod
    def validate_public_host(cls, v: Optional[str]) -> Optional[str]:
        return _validate_public_host(v)


class ServerBatchCreate(BaseModel):
    ips: List[str]
    name_prefix: str = Field(default="vps", min_length=1, max_length=255)
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_user: str = Field(default="root", min_length=1, max_length=255)
    ssh_key_id: uuid.UUID
    cf_config_id: uuid.UUID
    hysteria2_port: int = Field(default=443, ge=1, le=65535)
    reality_port: int = Field(default=443, ge=1, le=65535)
    reality_dest: str = "dl.google.com:443"
    reality_server_name: str = "dl.google.com"
    subdomain_prefix: Optional[str] = Field(default=None, max_length=50)
    install_mtproxy: bool = False
    mtproxy_port: int = Field(default=443, ge=1, le=65535)
    mtproxy_tls_domain: str = "www.google.com"

    @field_validator("ips")
    @classmethod
    def validate_ips(cls, v: list[str]) -> list[str]:
        return [_validate_ip(ip.strip()) for ip in v if ip.strip()]

    @field_validator("mtproxy_tls_domain")
    @classmethod
    def validate_tls_domain(cls, v: str) -> str:
        return _validate_domain(v)

class ServerUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=255)
    ip: Optional[str] = None
    ssh_port: Optional[int] = Field(default=None, ge=1, le=65535)
    ssh_user: Optional[str] = Field(default=None, max_length=255)
    ssh_key_id: Optional[uuid.UUID] = None
    cf_config_id: Optional[uuid.UUID] = None
    nat_enabled: Optional[bool] = None
    public_host: Optional[str] = None
    hysteria2_enabled: Optional[bool] = None
    hysteria2_port: Optional[int] = Field(default=None, ge=1, le=65535)
    hysteria2_public_port: Optional[int] = Field(default=None, ge=1, le=65535)
    vless_reality_enabled: Optional[bool] = None
    vless_reality_public_port: Optional[int] = Field(default=None, ge=1, le=65535)
    reality_port: Optional[int] = Field(default=None, ge=1, le=65535)
    reality_dest: Optional[str] = None
    reality_server_name: Optional[str] = None
    subdomain_prefix: Optional[str] = Field(default=None, max_length=50)

    @field_validator("ip")
    @classmethod
    def validate_ip(cls, v: str | None) -> str | None:
        if v is not None:
            return _validate_ip(v)
        return v

    @field_validator("public_host")
    @classmethod
    def validate_public_host(cls, v: Optional[str]) -> Optional[str]:
        return _validate_public_host(v)


class ServerResponse(BaseModel):
    id: uuid.UUID
    name: str
    ip: str
    ssh_port: int
    ssh_user: str
    ssh_key_id: uuid.UUID
    cf_config_id: uuid.UUID
    subdomain: Optional[str] = None
    fqdn: Optional[str] = None
    subdomain_prefix: Optional[str] = None
    nat_enabled: bool = False
    public_host: Optional[str] = None
    hysteria2_enabled: bool = True
    hysteria2_port: int
    hysteria2_public_port: Optional[int] = None
    vless_reality_enabled: bool = True
    vless_reality_public_port: Optional[int] = None
    reality_port: int
    reality_public_key: Optional[str] = None
    reality_short_id: Optional[str] = None
    reality_dest: str
    reality_server_name: str
    hardened: bool = False
    status: str
    status_message: Optional[str] = None
    last_health_check: Optional[datetime] = None
    sing_box_version: Optional[str] = None
    system_stats: Optional[dict[str, Any]] = None
    mtproxy_enabled: bool = False
    mtproxy_port: Optional[int] = None
    mtproxy_tls_domain: Optional[str] = None
    mtproxy_link: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


# Users
class UserCreate(BaseModel):
    username: str
    traffic_limit_bytes: Optional[int] = None
    expires_at: Optional[datetime] = None

class UserUpdate(BaseModel):
    username: Optional[str] = None
    traffic_limit_bytes: Optional[int] = None
    expires_at: Optional[datetime] = None
    enabled: Optional[bool] = None

class UserResponse(BaseModel):
    id: uuid.UUID
    username: str
    uuid: uuid.UUID
    hysteria2_password: str
    sub_token: Optional[str] = None
    traffic_limit_bytes: Optional[int] = None
    traffic_used_bytes: int = 0
    expires_at: Optional[datetime] = None
    enabled: bool = True
    created_at: datetime

    class Config:
        from_attributes = True

class UserDetailResponse(UserResponse):
    traffic_by_server: Optional[List[dict]] = None


# Traffic
class TrafficRecord(BaseModel):
    server_id: uuid.UUID
    user_id: uuid.UUID
    bytes_up: int
    bytes_down: int
    recorded_at: datetime

    class Config:
        from_attributes = True


# Stats
class StatsResponse(BaseModel):
    total_servers: int
    online_servers: int
    total_jumphosts: int = 0
    online_jumphosts: int = 0
    total_users: int
    active_users: int
    total_traffic_bytes: int


# Password change
class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


# Jumphosts
class JumphostCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    ip: str
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_user: str = Field(default="root", min_length=1, max_length=255)
    ssh_key_id: uuid.UUID
    install_mtproxy: bool = False
    mtproxy_port: int = Field(default=443, ge=1, le=65535)
    mtproxy_tls_domain: str = "www.google.com"

    @field_validator("ip")
    @classmethod
    def validate_ip(cls, v: str) -> str:
        return _validate_ip(v)

    @field_validator("mtproxy_tls_domain")
    @classmethod
    def validate_tls_domain(cls, v: str) -> str:
        return _validate_domain(v)


class JumphostUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=255)
    ip: Optional[str] = None
    ssh_port: Optional[int] = Field(default=None, ge=1, le=65535)
    ssh_user: Optional[str] = Field(default=None, max_length=255)
    ssh_key_id: Optional[uuid.UUID] = None

    @field_validator("ip")
    @classmethod
    def validate_ip(cls, v: str | None) -> str | None:
        if v is not None:
            return _validate_ip(v)
        return v


class JumphostResponse(BaseModel):
    id: uuid.UUID
    name: str
    ip: str
    ssh_port: int
    ssh_user: str
    ssh_key_id: uuid.UUID
    shadowsocks_port: Optional[int] = None
    shadowsocks_method: str = "2022-blake3-aes-128-gcm"
    hardened: bool = False
    status: str
    status_message: Optional[str] = None
    last_health_check: Optional[datetime] = None
    sing_box_version: Optional[str] = None
    system_stats: Optional[dict[str, Any]] = None
    mtproxy_enabled: bool = False
    mtproxy_port: Optional[int] = None
    mtproxy_tls_domain: Optional[str] = None
    mtproxy_link: Optional[str] = None
    mtproxy_relay_server_id: Optional[uuid.UUID] = None
    created_at: datetime

    class Config:
        from_attributes = True


# Server-to-jumphost GOST tunnel bindings
class ServerJumphostTunnelCreate(BaseModel):
    server_id: uuid.UUID
    jumphost_id: uuid.UUID
    enabled: bool = False
    connection_mode: str = Field(default="reverse", pattern=r"^(auto|forward|reverse)$")
    tcp_transport: str = Field(default="tls", pattern=r"^(tls|wss)$")
    udp_transport: str = Field(default="quic", pattern=r"^(quic|dtls)$")
    vless_reality_enabled: bool = True
    hysteria2_enabled: bool = True
    tcp_relay_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_relay_port: Optional[int] = Field(default=None, ge=1, le=65535)
    tcp_tunnel_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_tunnel_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_probe_port: Optional[int] = Field(default=None, ge=1, le=65535)
    auth_secret: Optional[str] = Field(default=None, min_length=16, max_length=255)


class ServerJumphostTunnelUpdate(BaseModel):
    jumphost_id: Optional[uuid.UUID] = None
    enabled: Optional[bool] = None
    connection_mode: Optional[str] = Field(default=None, pattern=r"^(auto|forward|reverse)$")
    tcp_transport: Optional[str] = Field(default=None, pattern=r"^(tls|wss)$")
    udp_transport: Optional[str] = Field(default=None, pattern=r"^(quic|dtls)$")
    vless_reality_enabled: Optional[bool] = None
    hysteria2_enabled: Optional[bool] = None
    tcp_relay_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_relay_port: Optional[int] = Field(default=None, ge=1, le=65535)
    tcp_tunnel_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_tunnel_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_probe_port: Optional[int] = Field(default=None, ge=1, le=65535)
    auth_secret: Optional[str] = Field(default=None, min_length=16, max_length=255)


class ServerJumphostTunnelResponse(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    jumphost_id: uuid.UUID
    enabled: bool
    connection_mode: str
    tcp_transport: str
    udp_transport: str
    vless_reality_enabled: bool
    hysteria2_enabled: bool
    tcp_relay_port: Optional[int] = None
    udp_relay_port: Optional[int] = None
    tcp_tunnel_port: Optional[int] = None
    udp_tunnel_port: Optional[int] = None
    udp_probe_port: Optional[int] = None
    auth_secret_configured: bool = False
    status: str
    status_message: Optional[str] = None
    tcp_health_status: str = "unknown"
    udp_health_status: str = "unknown"
    last_health_check: Optional[datetime] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True



# Dual-Jumphost GOST tunnels
class GostTunnelCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    endpoint_a_jumphost_id: uuid.UUID
    endpoint_b_jumphost_id: uuid.UUID
    tcp_enabled: bool = True
    tcp_transport: str = Field(default="tls", pattern=r"^(tls|wss)$")
    tcp_listen_port: int = Field(..., ge=1, le=65535)
    tcp_forward_port: int = Field(..., ge=1, le=65535)
    udp_enabled: bool = False
    udp_forward_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_probe_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_target_port: Optional[int] = Field(default=None, ge=1, le=65535)
    target_host: str = Field(default="127.0.0.1", min_length=1, max_length=255)
    target_port: int = Field(..., ge=1, le=65535)
    auth_secret: Optional[str] = Field(default=None, min_length=16, max_length=255)


class GostTunnelUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    endpoint_a_jumphost_id: Optional[uuid.UUID] = None
    endpoint_b_jumphost_id: Optional[uuid.UUID] = None
    tcp_enabled: Optional[bool] = None
    tcp_transport: Optional[str] = Field(default=None, pattern=r"^(tls|wss)$")
    tcp_listen_port: Optional[int] = Field(default=None, ge=1, le=65535)
    tcp_forward_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_enabled: Optional[bool] = None
    udp_forward_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_probe_port: Optional[int] = Field(default=None, ge=1, le=65535)
    udp_target_port: Optional[int] = Field(default=None, ge=1, le=65535)
    target_host: Optional[str] = Field(default=None, min_length=1, max_length=255)
    target_port: Optional[int] = Field(default=None, ge=1, le=65535)
    auth_secret: Optional[str] = Field(default=None, min_length=16, max_length=255)


class GostTunnelResponse(BaseModel):
    id: uuid.UUID
    name: str
    endpoint_a_jumphost_id: uuid.UUID
    endpoint_b_jumphost_id: uuid.UUID
    tcp_enabled: bool
    tcp_transport: str
    tcp_listen_port: int
    tcp_forward_port: int
    udp_enabled: bool
    udp_forward_port: Optional[int] = None
    udp_probe_port: Optional[int] = None
    udp_target_port: Optional[int] = None
    target_host: str
    target_port: int
    tcp_health_status: str = "unknown"
    udp_health_status: str = "unknown"
    auth_secret_configured: bool = False
    status: str
    status_message: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


# MTProxy install request
class MtproxyInstallRequest(BaseModel):
    port: int = Field(default=443, ge=1, le=65535)
    tls_domain: str = Field(default="www.google.com", min_length=1, max_length=255)

    @field_validator("tls_domain")
    @classmethod
    def validate_tls_domain(cls, v: str) -> str:
        return _validate_domain(v)


class MtproxyRelayRequest(BaseModel):
    server_id: uuid.UUID
    port: int = Field(default=443, ge=1, le=65535)
    tls_domain: str = Field(default="www.google.com", min_length=1, max_length=255)

    @field_validator("tls_domain")
    @classmethod
    def validate_tls_domain(cls, v: str) -> str:
        return _validate_domain(v)


# Routing Rules
class RoutingRuleCreate(BaseModel):
    domain_pattern: str = Field(..., min_length=1, max_length=500)
    match_type: str = Field(default="domain-suffix", pattern=r"^(domain|domain-suffix|domain-keyword|domain-regex)$")
    action: str = Field(default="proxy", pattern=r"^(proxy|direct)$")
    order: int = 0


class RoutingRuleUpdate(BaseModel):
    domain_pattern: Optional[str] = Field(default=None, max_length=500)
    match_type: Optional[str] = Field(default=None, pattern=r"^(domain|domain-suffix|domain-keyword|domain-regex)$")
    action: Optional[str] = Field(default=None, pattern=r"^(proxy|direct)$")
    order: Optional[int] = None


class RoutingRuleResponse(BaseModel):
    id: uuid.UUID
    user_id: Optional[uuid.UUID] = None
    domain_pattern: str
    match_type: str
    action: str
    order: int
    created_at: datetime

    class Config:
        from_attributes = True


class GeoRuleEntry(BaseModel):
    id: str
    action: str = Field(default="DIRECT", pattern=r"^(DIRECT|Proxy|REJECT)$")


class UserRoutingConfigUpsert(BaseModel):
    geo_rules: Optional[List[GeoRuleEntry]] = None
    jumphost_id: Optional[uuid.UUID] = None
    jumphost_protocol: str = Field(default="ss", pattern=r"^(ss|ssh)$")


class UserRoutingConfigResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    geo_rules: Optional[List[dict]] = None
    jumphost_id: Optional[uuid.UUID] = None
    jumphost_protocol: str = "ss"
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# Chain Configs (Visual Proxy Chain Editor)
class ChainConfigCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    graph_data: dict

class ChainConfigUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = None
    graph_data: Optional[dict] = None

class ChainConfigResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    description: Optional[str] = None
    graph_data: dict
    generated_config: Optional[dict] = None
    is_valid: bool = False
    validation_errors: Optional[List[dict]] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class ChainConfigListResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: Optional[str] = None
    is_valid: bool = False
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class GraphValidationResult(BaseModel):
    is_valid: bool
    errors: List[dict] = []
    warnings: List[dict] = []
    info: List[dict] = []
