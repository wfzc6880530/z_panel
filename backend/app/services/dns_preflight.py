"""Remote DNS preflight for ACME-capable sing-box deployments.

The check repairs only IPv6 nameservers which have no IPv6 route. It does not
disable IPv6 or alter reachable resolvers.
"""


def build_dns_preflight_script() -> str:
    """Return a POSIX shell script to validate and safely repair remote DNS."""
    return r"""set -eu
RESOLV_CONF=/etc/resolv.conf
test -r "$RESOLV_CONF" || { echo "DNS_PREFLIGHT_FAILED: $RESOLV_CONF is unreadable"; exit 20; }

BAD_V6=""
while read -r ns; do
    case "$ns" in
        *:*)
            if ! ip -6 route get "$ns" >/dev/null 2>&1; then
                BAD_V6="${BAD_V6} ${ns}"
            fi
            ;;
    esac
done <<EOF
$(awk '$1 == "nameserver" {print $2}' "$RESOLV_CONF")
EOF

if [ -n "$BAD_V6" ]; then
    echo "DNS_PREFLIGHT: unreachable IPv6 resolver(s):$BAD_V6"
    if systemctl is-active --quiet systemd-resolved 2>/dev/null; then
        install -d -m 0755 /etc/systemd/resolved.conf.d
        cat > /etc/systemd/resolved.conf.d/90-zpanel-acme-dns.conf <<'ZPANEL_DNS_EOF'
[Resolve]
DNS=1.1.1.1 8.8.8.8
FallbackDNS=1.0.0.1 8.8.4.4
ZPANEL_DNS_EOF
        systemctl restart systemd-resolved
        resolvectl flush-caches >/dev/null 2>&1 || true
        echo "DNS_PREFLIGHT: configured persistent systemd-resolved IPv4 DNS"
    elif [ -L "$RESOLV_CONF" ]; then
        echo "DNS_PREFLIGHT_FAILED: $RESOLV_CONF is managed by $(readlink "$RESOLV_CONF"); refusing to overwrite it. Configure the active network manager with IPv4 DNS 1.1.1.1 and 8.8.8.8."
        exit 21
    else
        cp -p "$RESOLV_CONF" "${RESOLV_CONF}.zpanel-backup"
        BAD_V6_LIST="$BAD_V6" python3 - <<'PY'
import os
path = "/etc/resolv.conf"
bad = set(os.environ["BAD_V6_LIST"].split())
with open(path, encoding="utf-8") as f:
    lines = f.readlines()
kept = [
    line for line in lines
    if not (line.split()[:1] == ["nameserver"] and len(line.split()) > 1
            and line.split()[1] in bad)
]
if not any(line.split()[:1] == ["nameserver"] and len(line.split()) > 1
           and ":" not in line.split()[1] for line in kept):
    kept.append("nameserver 1.1.1.1\n")
with open(path, "w", encoding="utf-8") as f:
    f.writelines(kept)
PY
        echo "DNS_PREFLIGHT: removed only unreachable IPv6 resolver entries; backup saved"
    fi
fi

for domain in acme-v02.api.letsencrypt.org api.cloudflare.com; do
    if ! getent ahostsv4 "$domain" >/dev/null 2>&1; then
        echo "DNS_PREFLIGHT_FAILED: cannot resolve $domain over IPv4"
        exit 22
    fi
done
echo "DNS_PREFLIGHT_OK: Let's Encrypt and Cloudflare resolve over IPv4"
""".strip()
