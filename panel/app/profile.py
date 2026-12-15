"""
One profile per user that contains EVERY way to reach the server, with automatic switching:

    AWG-UDP        AmneziaWG over UDP          (fast)
    Reality-TCP    VLESS + Reality over TCP    (looks like HTTPS to a real site; works where UDP is limited)
    Reality-XHTTP  VLESS + Reality, XHTTP      (second TCP variant)

Clash/Mihomo-based apps (FlClash, Clash Verge Rev, Clash Mi, Stash ...) read the YAML and put the
three into an `url-test` group: they keep probing all of them and use the fastest one that works,
so when an operator starts throttling UDP the app moves to TCP by itself - nobody has to change
anything. Apps that only speak VLESS (v2rayNG, Hiddify, Streisand, V2Box, Shadowrocket ...) get the
vless:// list instead.

The AmneziaWG entry is only included for the classic 1.x obfuscation profile (what Mihomo documents:
Jc/Jmin/Jmax, S1/S2, H1-H4 as plain numbers). With the 2.0 profile it is left out and the YAML
contains the TCP entries only - the .conf for the Amnezia app is still available as before.
"""
import base64
import json
import re

from . import awg, config, xray


def _q(v) -> str:
    """YAML scalar: JSON strings are valid YAML, so names with quotes / Persian text are safe."""
    return json.dumps(v, ensure_ascii=False)


def awg_supported_in_yaml() -> bool:
    """True for the classic profile: no S3/S4 and plain-number headers."""
    if config.AWG_S3 or config.AWG_S4:
        return False
    return all(re.fullmatch(r"\d+", str(h)) for h in (config.AWG_H1, config.AWG_H2, config.AWG_H3, config.AWG_H4))


def available(row) -> bool:
    return bool(xray.enabled() or awg_supported_in_yaml())


def clash_yaml(row) -> str:
    name = row["name"] or "user"
    lines = [
        f"# {name} - auto-switching profile (UDP + TCP). Import into FlClash / Clash Verge Rev / Clash Mi.",
        "mixed-port: 7890",
        "allow-lan: false",
        "mode: rule",
        "log-level: warning",
        "proxies:",
    ]
    names = []

    if awg_supported_in_yaml():
        jc, jmin, jmax = (awg.junk_for(row["private_key"]) if config.RANDOMIZE_JUNK
                          else (int(config.AWG_JC), int(config.AWG_JMIN), int(config.AWG_JMAX)))
        lines += [
            "  - name: AWG-UDP",
            "    type: wireguard",
            f"    server: {_q(config.SERVER_ENDPOINT)}",
            f"    port: {int(config.SERVER_PORT)}",
            f"    ip: {_q(row['ip_address'])}",
            *([f"    ipv6: {_q(row['ipv6_address'])}"] if row["ipv6_address"] else []),
            f"    private-key: {_q(row['private_key'])}",
            f"    public-key: {_q(config.SERVER_PUBLIC_KEY)}",
            f"    pre-shared-key: {_q(row['preshared_key'])}",
            '    allowed-ips: ["0.0.0.0/0", "::/0"]',
            "    udp: true",
            f"    mtu: {int(config.CLIENT_MTU)}",
            "    amnezia-wg-option:",
            f"      jc: {jc}",
            f"      jmin: {jmin}",
            f"      jmax: {jmax}",
            f"      s1: {int(config.AWG_S1)}",
            f"      s2: {int(config.AWG_S2)}",
            f"      h1: {int(config.AWG_H1)}",
            f"      h2: {int(config.AWG_H2)}",
            f"      h3: {int(config.AWG_H3)}",
            f"      h4: {int(config.AWG_H4)}",
        ]
        names.append("AWG-UDP")

    if xray.enabled():
        base = [
            "    type: vless",
            f"    server: {_q(config.SERVER_ENDPOINT)}",
        ]
        reality = [
            "    tls: true",
            f"    servername: {_q(config.XRAY_SNI)}",
            f"    client-fingerprint: {_q(config.XRAY_FP)}",
            "    reality-opts:",
            f"      public-key: {_q(config.XRAY_PUBLIC_KEY)}",
            f"      short-id: {_q(config.XRAY_SHORT_ID)}",
        ]
        for spec in xray.inbound_specs():
            if spec["network"] == "tcp":
                nm = "Reality-TCP"
                lines += [f"  - name: {nm}", *base, f"    port: {spec['port']}", f"    uuid: {_q(row['xray_uuid'])}",
                          "    network: tcp", "    udp: true", f"    flow: {_q(spec['flow'])}", *reality]
            else:
                nm = "Reality-XHTTP"
                lines += [f"  - name: {nm}", *base, f"    port: {spec['port']}", f"    uuid: {_q(row['xray_uuid'])}",
                          "    network: xhttp", *reality,
                          "    xhttp-opts:", f"      path: {_q(config.XRAY_XHTTP_PATH)}", "      mode: auto"]
            names.append(nm)

    lines += [
        "proxy-groups:",
        "  - name: Auto",
        "    type: url-test",
        f"    proxies: [{', '.join(names)}]",
        "    url: http://www.gstatic.com/generate_204",
        "    interval: 120",
        "    tolerance: 150",
        "  - name: VPN",
        "    type: select",
        f"    proxies: [Auto, {', '.join(names)}]",
        "rules:",
        "  - IP-CIDR,10.0.0.0/8,DIRECT,no-resolve",
        "  - IP-CIDR,172.16.0.0/12,DIRECT,no-resolve",
        "  - IP-CIDR,192.168.0.0/16,DIRECT,no-resolve",
        "  - IP-CIDR,127.0.0.0/8,DIRECT,no-resolve",
        "  - MATCH,VPN",
        "",
    ]
    return "\n".join(lines)


def links_text(row) -> str:
    return "\n".join(l["url"] for l in xray.share_links(row["name"], row["xray_uuid"]))


def links_base64(row) -> str:
    return base64.b64encode(links_text(row).encode()).decode()


def wants_clash(user_agent: str, fmt: str = "") -> bool:
    if fmt:
        return fmt.lower() in ("clash", "mihomo", "yaml")
    ua = (user_agent or "").lower()
    return any(k in ua for k in ("clash", "mihomo", "stash", "flclash", "verge", "meta"))
