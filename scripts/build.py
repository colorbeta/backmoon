#!/usr/bin/env python3
"""Build all backmoon client profiles and Sub-Store bundle from src/base.yaml."""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
TARGETS_DIR = SRC_DIR / "targets"
SUBSTORE_DIR = REPO_ROOT / "substore"

TARGET_ORDER = [
    "mihomo.yaml",
    "openclash.yaml",
    "flclash.yaml",
    "flclash_android.yaml",
    "stash.yaml",
    "loon.yaml",
]

PUBLIC_PLACEHOLDERS = {
    "provider_name": "Airport",
    "provider_path": "./providers/airport.yaml",
    "sub_url": "https://example.com/replace-with-your-subscription",
    "secret": "replace-with-strong-secret",
}

SUBSTORE_PLACEHOLDERS = {
    "provider_name": "__PROVIDER_NAME__",
    "provider_path": "__PROVIDER_PATH__",
    "sub_url": "__SUB_URL__",
    "secret": "__SECRET__",
    "loon_remote_proxy": "__LOON_REMOTE_PROXY__",
}


def yaml_scalar(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val)
    if s == "*":
        return "'*'"
    if s == "off":
        return '"off"'
    if s in {"", "null", "true", "false", "on", "yes", "no"}:
        return f"'{s}'"
    if any(ch in s for ch in ":{}[],&*#?|-<>=!%@`"):
        if "'" not in s:
            return f"'{s}'"
        return json.dumps(s, ensure_ascii=False)
    return s


def dump_yaml_lines(obj: Any, indent: int = 0) -> list[str]:
    pad = " " * indent
    lines: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = f'"{k}"' if any(ch in str(k) for ch in ":+,* ") else str(k)
            if isinstance(v, dict):
                lines.append(f"{pad}{key_str}:")
                lines.extend(dump_yaml_lines(v, indent + 2))
            elif isinstance(v, list):
                lines.append(f"{pad}{key_str}:")
                lines.extend(dump_yaml_lines(v, indent))
            else:
                lines.append(f"{pad}{key_str}: {yaml_scalar(v)}")
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                lines.extend(dump_yaml_lines_dict_item(item, indent))
            else:
                lines.append(f"{pad}- {yaml_scalar(item)}")
    return lines


def dump_yaml_lines_dict_item(item: dict[str, Any], indent: int) -> list[str]:
    pad = " " * indent
    sub_pad = " " * (indent + 2)
    lines: list[str] = []
    first = True
    for k, v in item.items():
        prefix = f"{pad}- " if first else sub_pad
        first = False
        if isinstance(v, dict):
            lines.append(f"{prefix}{k}:")
            lines.extend(dump_yaml_lines(v, indent + 4))
        elif isinstance(v, list):
            if k == "proxies" and all(not isinstance(x, (dict, list)) for x in v) and len(v) > 1:
                joined = ", ".join(str(x) for x in v)
                lines.append(f"{prefix}{k}: [{joined}]")
            else:
                lines.append(f"{prefix}{k}:")
                for elem in v:
                    lines.append(f"{sub_pad}- {yaml_scalar(elem)}")
        else:
            lines.append(f"{prefix}{k}: {yaml_scalar(v)}")
    return lines


def render_yaml_profile(
    base: dict[str, Any],
    target: dict[str, Any],
    mode: str,
) -> str:
    fmt = target["format"]  # "mihomo" or "stash"
    is_stash = fmt == "stash"
    ph = PUBLIC_PLACEHOLDERS if mode == "public" else SUBSTORE_PLACEHOLDERS
    raw_base = base["repo_raw_base"]
    health_url = base["health_check_url"]
    include_apps = bool(target.get("include_applications", True))
    bottom_no_resolve = bool(target.get("bottom_no_resolve", True))
    include_tun = bool(target.get("include_tun", not is_stash))
    provider_name = ph["provider_name"]

    lines: list[str] = list(target["header"])

    top_overrides = target.get("top_overrides", {})
    defaults = base["defaults"]
    top_cfg: dict[str, Any] = {"mixed-port": defaults["mixed-port"]}
    if "redir-port" in top_overrides:
        top_cfg["redir-port"] = top_overrides["redir-port"]
    if "tproxy-port" in top_overrides:
        top_cfg["tproxy-port"] = top_overrides["tproxy-port"]
    top_cfg["allow-lan"] = top_overrides.get("allow-lan", defaults["allow-lan"])
    top_cfg["bind-address"] = top_overrides.get("bind-address", defaults["bind-address"])
    top_cfg["mode"] = defaults["mode"]
    if "find-process-mode" in top_overrides:
        top_cfg["find-process-mode"] = top_overrides["find-process-mode"]
    top_cfg["log-level"] = defaults["log-level"]
    top_cfg["ipv6"] = defaults["ipv6"]
    top_cfg["external-controller"] = defaults["external-controller"]
    lines.extend(dump_yaml_lines(top_cfg))
    lines.append(f"secret: '{ph['secret']}'")
    lines.append(f"unified-delay: {yaml_scalar(defaults['unified-delay'])}")

    if not is_stash:
        mc = base["mihomo_common"]
        lines.append(f"tcp-concurrent: {yaml_scalar(mc['tcp-concurrent'])}")
        lines.append(f"keep-alive-idle: {yaml_scalar(mc['keep-alive-idle'])}")
        lines.append(f"keep-alive-interval: {yaml_scalar(mc['keep-alive-interval'])}")
        if include_tun:
            lines.append("tun:")
            lines.extend(dump_yaml_lines(mc["tun"], indent=2))

    lines.append("profile:")
    lines.extend(dump_yaml_lines(defaults["profile"], indent=2))

    # DNS
    lines.append("dns:")
    if is_stash:
        dns = copy.deepcopy(target["dns"])
        fake_ip_filter = list(base["fake_ip_filter"]) + list(target.get("fake_ip_filter_extra", []))
        ordered_dns: dict[str, Any] = {}
        for k, v in dns.items():
            if k == "follow-rule":
                ordered_dns["fake-ip-filter"] = fake_ip_filter
            ordered_dns[k] = v
        for k, v in ordered_dns.items():
            if k == "fake-ip-filter":
                lines.append("  fake-ip-filter:")
                lines.append("  # T3 Connect / Cloudflare Tunnel, EasyTier, and personal domains need real destination addresses.")
                for entry in v:
                    lines.append(f"  - {yaml_scalar(entry)}")
            else:
                lines.extend(dump_yaml_lines({k: v}, indent=2))
    else:
        mc_dns = copy.deepcopy(base["mihomo_common"]["dns"])
        dns_listen = target.get("dns_listen")
        dns_listen_comment = target.get("dns_listen_comment")
        lines.append("  enable: true")
        if dns_listen:
            lines.append(f"  listen: {dns_listen}")
        elif dns_listen_comment:
            lines.append(f"  {dns_listen_comment}")
        lines.append(f"  ipv6: {yaml_scalar(mc_dns['ipv6'])}")
        lines.append(f"  enhanced-mode: {mc_dns['enhanced-mode']}")
        lines.append(f"  fake-ip-range: {mc_dns['fake-ip-range']}")
        lines.append(f"  use-hosts: {yaml_scalar(mc_dns['use-hosts'])}")
        lines.extend(dump_yaml_lines({"default-nameserver": mc_dns["default-nameserver"]}, indent=2))
        lines.extend(dump_yaml_lines({"nameserver": mc_dns["nameserver"]}, indent=2))
        fake_ip_filter = list(base["fake_ip_filter"]) + list(target.get("fake_ip_filter_extra", []))
        lines.append("  fake-ip-filter:")
        lines.append("  # T3 Connect / Cloudflare Tunnel, EasyTier, and personal domains need real destination addresses.")
        for entry in fake_ip_filter:
            lines.append(f"  - {yaml_scalar(entry)}")
        lines.append(f"  respect-rules: {yaml_scalar(mc_dns['respect-rules'])}")
        lines.extend(dump_yaml_lines({"proxy-server-nameserver": mc_dns["proxy-server-nameserver"]}, indent=2))
        lines.extend(dump_yaml_lines({"direct-nameserver": mc_dns["direct-nameserver"]}, indent=2))
        omit = set(target.get("dns_policy_omit", []))
        policy = {k: v for k, v in mc_dns["nameserver-policy"].items() if k not in omit}
        lines.extend(dump_yaml_lines({"nameserver-policy": policy}, indent=2))

    # proxy-providers
    lines.append("proxy-providers:")
    if is_stash:
        pp = {
            provider_name: {
                "type": "http",
                "benchmark-url": health_url,
                "benchmark-timeout": 5,
                "url": ph["sub_url"],
                "interval": 3600,
                "path": ph["provider_path"],
                "health-check": {
                    "enable": True,
                    "interval": 180,
                    "url": health_url,
                },
            }
        }
    else:
        pp = {
            provider_name: {
                "type": "http",
                "proxy": "DIRECT",
                "url": ph["sub_url"],
                "interval": 3600,
                "path": ph["provider_path"],
                "health-check": {
                    "enable": True,
                    "lazy": False,
                    "interval": 180,
                    "url": health_url,
                },
            }
        }
    lines.extend(dump_yaml_lines(pp, indent=2))

    # proxy-groups
    lines.append("proxy-groups:")
    ssid_direct = target.get("ssid_direct", [])
    for grp in base["proxy_groups"]:
        g: dict[str, Any] = {"name": grp["name"]}
        if grp.get("icon"):
            g["icon"] = f"{raw_base}/{grp['icon']}"
        g["type"] = grp["type"]
        if grp.get("hidden"):
            g["hidden"] = True

        if grp["type"] == "select":
            if grp.get("use_provider"):
                g["use"] = [provider_name]
            else:
                proxies = list(grp["proxies"])
                if is_stash and grp.get("stash_append_direct"):
                    proxies.append("DIRECT")
                g["proxies"] = proxies
                if is_stash and grp.get("stash_ssid_default") and ssid_direct:
                    ssid_policy = {ssid: "DIRECT" for ssid in ssid_direct}
                    ssid_policy["default"] = grp["stash_ssid_default"]
                    g["ssid-policy"] = ssid_policy
        elif grp["type"] == "url-test":
            if is_stash and grp.get("stash_reject_fallback"):
                g["proxies"] = ["REJECT"]
            if grp.get("use_provider"):
                g["use"] = [provider_name]
            if grp.get("exclude-filter"):
                g["exclude-filter"] = grp["exclude-filter"]
            if grp.get("filter"):
                g["filter"] = grp["filter"]
            g["url"] = health_url
            g["interval"] = 180
            g["tolerance"] = 50
            g["lazy"] = False
        elif grp["type"] == "fallback":
            g["proxies"] = list(grp["proxies"])
            g["url"] = health_url
            g["interval"] = 180
            g["lazy"] = False

        lines.extend(dump_yaml_lines_dict_item(g, indent=0))

    # rules
    lines.append("rules:")
    if target.get("rules_comment"):
        lines.append(target["rules_comment"])
    extra_after_forbid = target.get("extra_rules_after_forbid", [])
    process_names = target.get("process_names", [])

    for r in base["rules"]:
        kind = r["kind"]
        if kind == "extra_after_forbid":
            for extra in extra_after_forbid:
                lines.append(f"- {extra}")
        elif kind == "google_split":
            if is_stash:
                lines.append("- RULE-SET,Google,ForeignFly")
            else:
                lines.append("- RULE-SET,GoogleDomain,ForeignFly")
                lines.append("- RULE-SET,GoogleIP,ForeignFly,no-resolve")
        elif kind == "process_rules":
            for proc in process_names:
                lines.append(f"- PROCESS-NAME,{proc},ForeignFly")
        elif kind == "rule-set":
            if r.get("requires_applications") and not include_apps:
                continue
            parts = ["RULE-SET", r["name"], r["policy"]]
            if r.get("no_resolve") or (r.get("bottom_flag") and bottom_no_resolve):
                parts.append("no-resolve")
            lines.append("- " + ",".join(parts))
        elif kind == "geoip":
            parts = ["GEOIP", r["value"], r["policy"]]
            if r.get("bottom_flag") and bottom_no_resolve:
                parts.append("no-resolve")
            lines.append("- " + ",".join(parts))
        elif kind == "match":
            lines.append(f"- MATCH,{r['policy']}")

    # rule-providers
    lines.append("rule-providers:")
    rp_key = "stash" if is_stash else "mihomo"
    for rp in base["rule_providers"]:
        if rp.get("requires_applications") and not include_apps:
            continue
        spec = rp.get(rp_key)
        if not spec:
            continue
        entry: dict[str, Any] = {
            "type": "http",
            "behavior": spec["behavior"],
        }
        if "format" in spec:
            entry["format"] = spec["format"]
        if "url" in spec:
            entry["url"] = spec["url"]
            entry["path"] = spec["path"]
        else:
            rel_path = spec["path"]
            entry["url"] = f"{raw_base}/{rel_path}"
            entry["path"] = f"./{rel_path}"
        entry["interval"] = rp["interval"]
        lines.extend(dump_yaml_lines({rp["name"]: entry}, indent=2))

    return "\n".join(lines) + "\n"


def render_loon_profile(
    base: dict[str, Any],
    target: dict[str, Any],
    mode: str,
) -> str:
    raw_base = base["repo_raw_base"]
    health_url = base["health_check_url"]
    interval = target["interval"]
    tolerance = target["tolerance"]

    lines: list[str] = list(target["header"])
    lines.append("[General]")
    g = target["general"]
    lines.append(f"ip-mode = {g['ip-mode']}")
    lines.append(f"ipv6-vif = {g['ipv6-vif']}")
    lines.append(g["real-ip-comment"])
    lines.append("real-ip = " + ",".join(g["real-ip"]))
    lines.append(f"ssid-trigger = {g['ssid-trigger']}")
    lines.append(f"doh-server = {g['doh-server']}")
    lines.append(f"hijack-dns = {g['hijack-dns']}")
    lines.append(f"allow-wifi-access = {g['allow-wifi-access']}")
    lines.append(f"udp-fallback-mode = {g['udp-fallback-mode']}")
    lines.append(f"disable-stun = {g['disable-stun']}")
    lines.append(f"proxy-test-url = {g['proxy-test-url']}")
    lines.append(f"internet-test-url = {g['internet-test-url']}")
    lines.append(f"test-timeout = {g['test-timeout']}")
    lines.append(f"sni-sniffing = {g['sni-sniffing']}")

    lines.append("[Proxy]")
    lines.append("[Plugin]")
    lines.append(target["plugins_comment"])
    for p in target["plugins"]:
        enabled = "true" if p["enabled"] else "false"
        lines.append(f"{raw_base}/{p['path']},enabled={enabled}")

    lines.append("[Remote Proxy]")
    if mode == "public":
        lines.extend(target["placeholder_remote_proxies"])
    else:
        lines.append(SUBSTORE_PLACEHOLDERS["loon_remote_proxy"])

    lines.append("[Remote Filter]")
    for f in base["loon_remote_filters"]:
        lines.append(f'{f["name"]} = NameRegex, FilterKey = "{f["pattern"]}"')

    lines.append("[Proxy Group]")
    for grp in base["proxy_groups"]:
        if grp.get("loon_comment"):
            lines.append(grp["loon_comment"])
        members = grp.get("loon_members", grp.get("proxies", []))
        parts = [grp["type"], *members]
        if grp["type"] == "url-test":
            parts.extend([f"url={health_url}", f"interval={interval}", f"tolerance={tolerance}"])
        elif grp["type"] == "fallback":
            parts.extend([f"url={health_url}", f"interval={interval}"])
            if grp.get("loon_max_timeout"):
                parts.append(f"max-timeout={grp['loon_max_timeout']}")
        if grp.get("icon"):
            parts.append(f"img-url={raw_base}/{grp['icon']}")
        lines.append(f"{grp['name']} = " + ",".join(parts))

    lines.append("[Rule]")
    lines.extend(target["rules"])

    lines.append("[Remote Rule]")
    for rr in base["loon_remote_rules"]:
        url = rr["url"] if "url" in rr else f"{raw_base}/{rr['path']}"
        lines.append(f"{url},policy={rr['policy']},tag={rr['tag']},enabled=true")

    lines.append("[Mitm]")
    lines.append(target["mitm_comment"])
    lines.extend(target["mitm"])
    lines.append("[Host]")

    return "\n".join(lines) + "\n"


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_all() -> tuple[dict[Path, str], dict[str, str]]:
    base = load_yaml(SRC_DIR / "base.yaml")
    public_outputs: dict[Path, str] = {}
    substore_profiles: dict[str, str] = {}

    for filename in TARGET_ORDER:
        target = load_yaml(TARGETS_DIR / filename)
        name = target["name"]
        out_path = REPO_ROOT / target["output"]
        if target["format"] == "loon":
            public_outputs[out_path] = render_loon_profile(base, target, mode="public")
            substore_profiles[name] = render_loon_profile(base, target, mode="substore")
        else:
            public_outputs[out_path] = render_yaml_profile(base, target, mode="public")
            substore_profiles[name] = render_yaml_profile(base, target, mode="substore")

    return public_outputs, substore_profiles


def apply_substitutions(
    name: str,
    template: str,
    sub_store_api: str,
    collection: str = "AllNodes",
    provider_name: str = "AllNodes",
    provider_path: str = "./providers/allnodes.yaml",
    secret: str = "replace-with-strong-secret",
) -> str:
    api = sub_store_api.rstrip("/")
    if name == "loon":
        remote_line = (
            f"{provider_name} = {api}/download/collection/{collection},"
            "udp=default,fast-open=default,vmess-aead=true,skip-cert-verify=default,enabled=true"
        )
        return template.replace(SUBSTORE_PLACEHOLDERS["loon_remote_proxy"], remote_line)
    target_param = "Stash" if name == "stash" else "ClashMeta"
    sub_url = f"{api}/download/collection/{collection}?target={target_param}"
    return (
        template.replace(SUBSTORE_PLACEHOLDERS["provider_name"], provider_name)
        .replace(SUBSTORE_PLACEHOLDERS["provider_path"], provider_path)
        .replace(SUBSTORE_PLACEHOLDERS["sub_url"], sub_url)
        .replace(SUBSTORE_PLACEHOLDERS["secret"], secret)
    )


def sync_substore(api_base: str, profiles_json: str, file_name: str = "Backmoon") -> None:
    url = f"{api_base.rstrip('/')}/api/file/{file_name}"
    payload = json.dumps({"content": profiles_json}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="PATCH",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            print(f"Sub-Store PATCH {file_name}: HTTP {resp.status} ({len(payload)} bytes)")
            if resp.status >= 400:
                raise SystemExit(f"Sub-Store sync failed: {body}")
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")
        raise SystemExit(f"Sub-Store PATCH {file_name} failed: HTTP {err.code} {detail}") from err


def extract_secret_from_local(path: Path) -> str:
    if not path.exists():
        return "replace-with-strong-secret"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and data.get("secret"):
        return str(data["secret"])
    return "replace-with-strong-secret"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build backmoon client profiles and Sub-Store bundle.")
    parser.add_argument("--check", action="store_true", help="Verify generated files match disk without writing.")
    parser.add_argument(
        "--sync-substore",
        default=None,
        help="Sub-Store backend API base URL to PATCH /api/file/Backmoon with updated profiles.json (or set SUB_STORE_API).",
    )
    parser.add_argument(
        "--substore-file",
        default="Backmoon",
        help="Sub-Store file resource name (default: Backmoon).",
    )
    parser.add_argument(
        "--write-local",
        default=None,
        help="Optional directory to write private local profiles (requires --sub-store-api).",
    )
    parser.add_argument(
        "--sub-store-api",
        default=None,
        help="Sub-Store backend API base URL used when rendering --write-local profiles.",
    )
    args = parser.parse_args()

    public_outputs, substore_profiles = build_all()
    profiles_json = json.dumps(substore_profiles, ensure_ascii=False, indent=2) + "\n"
    profiles_path = SUBSTORE_DIR / "profiles.json"

    if args.check:
        drifted: list[str] = []
        for path, content in public_outputs.items():
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                drifted.append(str(path.relative_to(REPO_ROOT)))
        if not profiles_path.exists() or profiles_path.read_text(encoding="utf-8") != profiles_json:
            drifted.append(str(profiles_path.relative_to(REPO_ROOT)))
        if drifted:
            print("DRIFT DETECTED:")
            for item in drifted:
                print(f"  - {item}")
            return 1
        print("All generated files are up to date.")
        return 0

    for path, content in public_outputs.items():
        path.write_text(content, encoding="utf-8")
        print(f"Wrote {path.relative_to(REPO_ROOT)} ({len(content)} bytes)")

    SUBSTORE_DIR.mkdir(parents=True, exist_ok=True)
    profiles_path.write_text(profiles_json, encoding="utf-8")
    print(f"Wrote {profiles_path.relative_to(REPO_ROOT)} ({len(profiles_json)} bytes)")

    if args.write_local:
        api = args.sub_store_api or os.environ.get("SUB_STORE_API")
        if not api:
            raise SystemExit("--write-local requires --sub-store-api or SUB_STORE_API env var")
        local_dir = Path(args.write_local)
        local_dir.mkdir(parents=True, exist_ok=True)
        for filename in TARGET_ORDER:
            target = load_yaml(TARGETS_DIR / filename)
            name = target["name"]
            out_path = local_dir / target["output"]
            secret = (
                "replace-with-strong-secret"
                if name == "loon"
                else extract_secret_from_local(out_path)
            )
            rendered = "# PRIVATE LOCAL PROFILE - DO NOT UPLOAD OR COMMIT TO GIT.\n" + apply_substitutions(
                name=name,
                template=substore_profiles[name],
                sub_store_api=api,
                secret=secret,
            )
            out_path.write_text(rendered, encoding="utf-8")
            print(f"Wrote private local {out_path} ({len(rendered)} bytes)")

    sync_api = args.sync_substore or os.environ.get("SUB_STORE_API")
    if sync_api and not args.write_local:
        sync_substore(sync_api, profiles_json, file_name=args.substore_file)

    return 0


if __name__ == "__main__":
    sys.exit(main())
