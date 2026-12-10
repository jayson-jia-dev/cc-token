#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# <swiftbar.hideAbout>true</swiftbar.hideAbout>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideDisablePlugin>true</swiftbar.hideDisablePlugin>
# <swiftbar.hideSwiftBar>true</swiftbar.hideSwiftBar>
# <swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>
"""Read-only AI quota monitor for SwiftBar. No conversation scanning."""

import base64
import copy
import fcntl
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import getpass
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import signal
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlencode
import urllib.request
import warnings

VERSION = "2.2.0"
POLL_INTERVAL = 10 * 60
RATE_LIMIT_INTERVAL = 60 * 60
CLI_TIMEOUT = 25
CONFIG_FILE = Path.home() / ".config/cc-token/config.json"
CACHE_FILE = CONFIG_FILE.parent / "quota-cache.json"
DEFAULTS = {"balance_endpoint": {}, "balance_endpoints": [], "codex_homes": [], "grok_homes": [], "kimi": {}, "gemini": {}, "openai": {}}
GROK_BILLING_URL = "https://cli-chat-proxy.grok.com/v1/billing?format=credits"
GROK_DEFAULT_ISSUER = "https://auth.x.ai"
GROK_TOKEN_PATH = "/oauth2/token"
GROK_HEADERS = {
    "X-XAI-Token-Auth": "xai-grok-cli",
    "x-grok-client-version": "0.2.93",
    "x-grok-client-identifier": "grok-shell",
    "x-grok-client-mode": "headless",
    "User-Agent": "xai-grok-workspace/0.2.93",
}


def read_json(path):
    try:
        value = json.loads(Path(path).expanduser().read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def load_config():
    return dict(DEFAULTS, **read_json(CONFIG_FILE))


CFG = load_config()


def text(value):
    return str(value or "").replace("|", "／").replace("\n", " ").replace("\r", " ").strip()[:100]


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


_to_float = number


def timestamp(value):
    numeric = number(value)
    try:
        result = numeric if numeric is not None else datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        datetime.fromtimestamp(result)
        return result
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def fingerprint(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def claims(token):
    try:
        payload = token.split(".")[1]
        result = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return result if isinstance(result, dict) else {}
    except (ValueError, IndexError, TypeError, AttributeError):
        return {}


def masked_email(email):
    local, sep, domain = str(email or "").partition("@")
    return text(local[:2] + "•••@" + domain) if sep else ""


class QuotaError(Exception):
    pass


def _detect_macos_proxy():
    try:
        out = subprocess.run(["scutil", "--proxy"], capture_output=True, text=True, timeout=2).stdout
        values = dict(line.strip().split(" : ", 1) for line in out.splitlines() if " : " in line)
        host, port = values.get("HTTPSProxy", ""), values.get("HTTPSPort", "")
        if values.get("HTTPSEnable") == "1" and host and port.isdigit() and not any(c in host for c in "/@\r\n"):
            return "http://" + host + ":" + port
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def http_json(url, key, body=None, headers=None, prefer_system_proxy=False):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise QuotaError("https_required")
    fields = {"Authorization": "Bearer " + key, "Accept": "application/json"}
    fields.update(headers or {})
    if any("\r" in str(v) or "\n" in str(v) for v in fields.values()):
        raise QuotaError("invalid_credentials")
    config = ["url = " + json.dumps(url)]
    config += ["header = " + json.dumps(k + ": " + str(v)) for k, v in fields.items()]
    if body is not None:
        config += ['request = "POST"', 'header = "Content-Type: application/json"',
                   "data = " + json.dumps(json.dumps(body))]
    # Disable curlrc so it cannot enable redirects, traces or credential logging.
    command = ["curl", "-q", "--config", "-", "-sS", "--max-time", "8",
               "--proto", "=https", "--max-redirs", "0", "-w", "\n%{http_code}"]
    initial_proxy = _detect_macos_proxy() if prefer_system_proxy else None
    for attempt in range(1 if initial_proxy else 2):
        proxy = initial_proxy or (_detect_macos_proxy() if attempt else None)
        if attempt and not proxy:
            break
        try:
            result = subprocess.run(command + (["--proxy", proxy] if proxy else []),
                                    input="\n".join(config), text=True, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        raw, _, code = result.stdout.rpartition("\n")
        if code in ("401", "403", "429"):
            raise QuotaError({"401": "auth_error", "403": "access_denied", "429": "rate_limited"}[code])
        if code.startswith("3"):
            raise QuotaError("redirect_refused")
        if result.returncode == 0 and code.startswith("2"):
            try:
                data = json.loads(raw)
            except ValueError:
                raise QuotaError("invalid_response") from None
            if not isinstance(data, dict):
                raise QuotaError("invalid_response")
            return data
        if code in ("400", "404"):
            raise QuotaError("unsupported_endpoint")
        if result.returncode == 35 and body is None:
            # macOS LibreSSL 3.3.6 can fail TLS handshakes through local proxies; retry via Python OpenSSL TLS 1.3.
            return http_json_tls13(url, key, headers=headers, prefer_system_proxy=True)
    raise QuotaError("network_error")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise QuotaError("redirect_refused")


def http_json_tls13(url, key, headers=None, prefer_system_proxy=True):
    """HTTPS-only JSON GET using Python's OpenSSL (TLS 1.2+ with TLS 1.3 negotiation), never following redirects."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise QuotaError("https_required")
    fields = {"Authorization": "Bearer " + key, "Accept": "application/json"}
    fields.update(headers or {})
    if any("\r" in str(v) or "\n" in str(v) for v in fields.values()):
        raise QuotaError("invalid_credentials")
    initial_proxy = _detect_macos_proxy() if prefer_system_proxy else None
    proxies = [initial_proxy, initial_proxy] if initial_proxy else [None, _detect_macos_proxy()]
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    for index, proxy in enumerate(proxies):
        if index > 0 and not proxy:
            break
        if index > 0 and initial_proxy:
            time.sleep(0.3)
        handler = urllib.request.ProxyHandler({"https": proxy} if proxy else {})
        opener = urllib.request.build_opener(handler, urllib.request.HTTPSHandler(context=ctx), _NoRedirectHandler())
        req = urllib.request.Request(url, headers=fields, method="GET")
        try:
            with opener.open(req, timeout=8) as resp:
                raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
        except QuotaError:
            raise
        except HTTPError as exc:
            code = str(exc.code)
            if code in ("401", "403", "429"):
                raise QuotaError({"401": "auth_error", "403": "access_denied", "429": "rate_limited"}[code]) from None
            if code.startswith("3"):
                raise QuotaError("redirect_refused") from None
            if code in ("400", "404"):
                raise QuotaError("unsupported_endpoint") from None
            continue
        except (URLError, OSError, TimeoutError, ssl.SSLError):
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            raise QuotaError("invalid_response") from None
        if not isinstance(data, dict):
            raise QuotaError("invalid_response")
        return data
    raise QuotaError("network_error")


def _http_form_tls13(url, form_data, headers=None, prefer_system_proxy=True):
    """HTTPS-only form-urlencoded POST using Python's OpenSSL (TLS 1.2+/1.3), never following redirects."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise QuotaError("https_required")
    fields = {"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"}
    fields.update(headers or {})
    if any("\r" in str(v) or "\n" in str(v) for v in fields.values()):
        raise QuotaError("invalid_credentials")
    body = urlencode(form_data).encode("utf-8")
    initial_proxy = _detect_macos_proxy() if prefer_system_proxy else None
    proxies = [initial_proxy, initial_proxy] if initial_proxy else [None, _detect_macos_proxy()]
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    for index, proxy in enumerate(proxies):
        if index > 0 and not proxy:
            break
        if index > 0 and initial_proxy:
            time.sleep(0.3)
        handler = urllib.request.ProxyHandler({"https": proxy} if proxy else {})
        opener = urllib.request.build_opener(handler, urllib.request.HTTPSHandler(context=ctx), _NoRedirectHandler())
        req = urllib.request.Request(url, data=body, headers=fields, method="POST")
        try:
            with opener.open(req, timeout=8) as resp:
                raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
        except QuotaError:
            raise
        except HTTPError as exc:
            code = str(exc.code)
            if code in ("400", "401"):
                raise QuotaError("token_expired") from None
            if code == "403":
                raise QuotaError("access_denied") from None
            if code == "429":
                raise QuotaError("rate_limited") from None
            if code.startswith("3"):
                raise QuotaError("redirect_refused") from None
            if code == "404":
                raise QuotaError("unsupported_endpoint") from None
            continue
        except (URLError, OSError, TimeoutError, ssl.SSLError):
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            raise QuotaError("invalid_response") from None
        if not isinstance(data, dict):
            raise QuotaError("invalid_response")
        return data
    raise QuotaError("network_error")


def _balance_endpoints():
    entries = []
    for key in ("balance_endpoint", "balance_endpoints"):
        value = CFG.get(key)
        if isinstance(value, dict) and value:
            entries.append(value)
        elif isinstance(value, list):
            entries.extend(item for item in value if isinstance(item, dict))
    return entries


def _resolve_api_key(entry):
    key = entry.get("api_key")
    if isinstance(key, str) and key.strip():
        return key.strip()
    if entry.get("api_key_env"):
        key = os.environ.get(str(entry["api_key_env"]), "").strip()
        if key:
            return key
    if entry.get("api_key_file"):
        try:
            return Path(entry["api_key_file"]).expanduser().read_text().strip()
        except (OSError, TypeError, ValueError):
            return ""
    path, _, dotted = str(entry.get("api_key_from") or "").rpartition(":")
    if not path or not dotted:
        return ""
    current = read_json(path)
    for segment in dotted.split("."):
        current = current.get(segment) if isinstance(current, dict) else None
    return str(current).strip() if isinstance(current, (str, int, float)) else ""


def _parse_balance_payload(data):
    if not isinstance(data, dict):
        return None, None, None
    quota = data.get("quota")
    quota = quota if isinstance(quota, dict) else {}
    remaining = number(data.get("remaining", quota.get("remaining")))
    if remaining is not None:
        return remaining, number(quota.get("limit", data.get("limit"))), text(data.get("unit") or quota.get("unit") or "USD")
    infos = data.get("balance_infos")
    for info in infos if isinstance(infos, list) else []:
        if isinstance(info, dict) and number(info.get("total_balance")) is not None:
            return number(info["total_balance"]), None, text(info.get("currency") or "USD")
    return None, None, None


def _fetch_one_balance(entry):
    label = text(entry.get("label") or "Balance")
    key = _resolve_api_key(entry)
    url = str(entry.get("url") or "").rstrip("/")
    if not url or not key:
        return None, None, label
    try:
        path = "/" + str(entry.get("path") or "/usage").lstrip("/")
        remaining, limit, unit = _parse_balance_payload(http_json(url + path, key))
        if remaining is None:
            raise QuotaError("no_balance_field")
        return {"remaining": remaining, "limit": limit, "unit": unit, "label": label}, None, label
    except QuotaError as exc:
        return None, str(exc), label


def fetch_balances():
    entries = _balance_endpoints()
    if not entries:
        return []
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [item for item in pool.map(_fetch_one_balance, entries) if item[0] is not None or item[1]]


def window(name, remaining, reset=None, **extra):
    remaining = number(remaining)
    if remaining is None or not 0 <= remaining <= 100:
        return None
    return dict(name=text(name), remaining=remaining, reset=timestamp(reset), **extra)


def duration_name(seconds):
    value = number(seconds)
    if value is None or value <= 0:
        return "当前周期"
    if value == 604800:
        return "每周"
    if value % 86400 == 0:
        return "%g 天" % (value / 86400)
    if value % 3600 == 0:
        return "%g 小时" % (value / 3600)
    return "%g 分钟" % (value / 60)


def parse_codex(data, account_id=""):
    if account_id and data.get("account_id") != account_id:
        raise QuotaError("account_mismatch")
    windows = []
    limits = [("", data.get("rate_limit")), ("代码评审 · ", data.get("code_review_rate_limit"))]
    additional = data.get("additional_rate_limits")
    for item in additional if isinstance(additional, list) else []:
        if isinstance(item, dict):
            limits.append((text(item.get("limit_name") or item.get("metered_feature") or "附加额度") + " · ", item.get("rate_limit")))
    for prefix, limits_data in limits:
        if not isinstance(limits_data, dict):
            continue
        for key in ("primary_window", "secondary_window"):
            raw = limits_data.get(key)
            if not isinstance(raw, dict) or number(raw.get("used_percent")) is None:
                continue
            item = window(prefix + duration_name(raw.get("limit_window_seconds")),
                          100 - number(raw["used_percent"]), raw.get("reset_at"), headline=not prefix)
            if item:
                windows.append(item)
    credits = data.get("credits")
    credits = credits if isinstance(credits, dict) else {}
    result = {"plan": text(data.get("plan_type")), "windows": windows}
    if credits.get("unlimited") is True:
        result["credit_note"] = "额度未设上限"
    elif number(credits.get("balance")) is not None:
        result["credits"] = number(credits["balance"])
    if not windows and "credits" not in result and "credit_note" not in result:
        raise QuotaError("no_quota")
    return result


def parse_kimi(data):
    windows = []
    pools = data.get("usages")
    names = {"limit_5h": "5 小时", "limit_7d": "每周", "limit_week": "每周", "limit_month_total": "月度总额"}
    if isinstance(pools, dict):
        for key, name in names.items():
            raw = pools.get(key)
            if isinstance(raw, dict):
                ratio = number(raw.get("used_ratio"))
                item = window(name, 100 * (1 - ratio), raw.get("reset_time")) if ratio is not None else None
                if item and not any(w["name"] == name for w in windows):
                    windows.append(item)
    legacy = []
    if isinstance(data.get("usage"), dict):
        legacy.append(("每周", data["usage"]))
    limits = data.get("limits")
    for item in limits if isinstance(limits, list) else []:
        if isinstance(item, dict):
            period = item.get("window")
            period = period if isinstance(period, dict) else {}
            duration = number(period.get("duration"))
            scale = {"TIME_UNIT_MINUTE": 60, "TIME_UNIT_HOUR": 3600, "TIME_UNIT_DAY": 86400}.get(period.get("timeUnit"))
            legacy.append((duration_name(duration * scale) if duration and scale else "当前周期", item.get("detail")))
    for name, detail in legacy:
        if not isinstance(detail, dict):
            continue
        cap, left = number(detail.get("limit")), number(detail.get("remaining"))
        if cap is None or cap <= 0 or left is None:
            continue
        item = window(name, 100 * left / cap, detail.get("resetTime"), count=left, limit=cap)
        if not item:
            continue
        same = next((w for w in windows if w["name"] == name), None)
        if same:
            matching_reset = same["reset"] is not None and item["reset"] is not None and abs(same["reset"] - item["reset"]) <= 2
            if matching_reset and item["remaining"] < same["remaining"]:
                same.update(item)
        else:
            windows.append(item)
    if not windows:
        raise QuotaError("no_quota")
    return {"windows": windows}


GROK_JWT_TIERS = {
    0: "Free",
    1: "SuperGrok",
    2: "X Basic",
    3: "X Premium",
    4: "X Premium+",
    5: "SuperGrok Heavy",
    6: "SuperGrok Lite",
    7: "SuperGrok Plus",
}

GROK_STRING_TIERS = {
    "free": "Free",
    "supergrok": "SuperGrok",
    "grokpro": "SuperGrok",
    "subscription_tier_grok_pro": "SuperGrok",
    "supergrok_heavy": "SuperGrok Heavy",
    "supergrokpro": "SuperGrok Heavy",
    "supergrokheavy": "SuperGrok Heavy",
    "heavy": "SuperGrok Heavy",
    "subscription_tier_super_grok_pro": "SuperGrok Heavy",
    "supergrok_lite": "SuperGrok Lite",
    "supergroklite": "SuperGrok Lite",
    "subscription_tier_super_grok_lite": "SuperGrok Lite",
    "supergrok_plus": "SuperGrok Plus",
    "supergrokplus": "SuperGrok Plus",
    "subscription_tier_super_grok_plus": "SuperGrok Plus",
    "x_basic": "X Basic",
    "x_premium": "X Premium",
    "x_premium_plus": "X Premium+",
    "plus": "X · Plus",
    "premium": "X · Premium",
    "super": "X · Super",
    "ultra": "X · Ultra",
}


def grok_tier_name(raw):
    if isinstance(raw, bool) or raw is None:
        return ""
    if isinstance(raw, (int, float)):
        value = number(raw)
        if value is not None and value >= 0 and value == int(value):
            return GROK_JWT_TIERS.get(int(value), "")
        return ""
    if not isinstance(raw, str):
        return ""
    label = text(raw)
    lower = label.casefold()
    if not label or any(tok in lower for tok in ("token", "bearer", "secret")) or lower.startswith("sk-"):
        return ""
    normalized = lower.replace("-", "_").replace(" ", "_")
    return GROK_STRING_TIERS.get(normalized, label if len(label) <= 40 else "")


def _grok_cent(value):
    if isinstance(value, dict):
        return number(value.get("val", 0))
    return number(value)


def parse_grok(data, default_plan=""):
    if not isinstance(data, dict):
        raise QuotaError("invalid_response")
    cfg = data.get("config")
    cfg = cfg if isinstance(cfg, dict) else {}
    used_percent = None
    period_name = "包含额度"
    reset = None

    raw_period = cfg.get("currentPeriod")
    raw_period = raw_period if isinstance(raw_period, dict) else {}
    period_type = str(raw_period.get("type") or "")
    if period_type == "USAGE_PERIOD_TYPE_WEEKLY":
        period_name = "每周"
    elif period_type == "USAGE_PERIOD_TYPE_MONTHLY":
        period_name = "每月"
    reset = timestamp(raw_period.get("end")) or timestamp(cfg.get("billingPeriodEnd"))

    raw_credit_used = cfg.get("creditUsagePercent")
    if raw_credit_used is not None:
        credit_used = number(raw_credit_used)
        if credit_used is None or not 0.0 <= credit_used <= 100.0:
            raise QuotaError("invalid_response")
        used_percent = credit_used
    elif period_type in ("USAGE_PERIOD_TYPE_WEEKLY", "USAGE_PERIOD_TYPE_MONTHLY"):
        # Immediately after reset, API omits creditUsagePercent while returning currentPeriod.
        used_percent = 0.0
    else:
        limit_cents = _grok_cent(cfg.get("monthlyLimit"))
        used_cents = _grok_cent(cfg.get("used"))
        if limit_cents is not None and limit_cents > 0 and used_cents is not None:
            used_percent = (used_cents / limit_cents) * 100.0
            period_name = "每月"
        else:
            legacy_limit = _grok_cent(data.get("monthlyLimit"))
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            legacy_used = _grok_cent(usage.get("totalUsed"))
            if legacy_used is None:
                legacy_used = _grok_cent(usage.get("includedUsed"))
            cycle = data.get("billingCycle") if isinstance(data.get("billingCycle"), dict) else {}
            if legacy_limit is not None and legacy_limit > 0 and legacy_used is not None:
                used_percent = (legacy_used / legacy_limit) * 100.0
                period_name = "每月"
                reset = reset or timestamp(cycle.get("billingPeriodEnd"))

    if used_percent is None or not 0.0 <= used_percent <= 100.0:
        raise QuotaError("no_quota")
    win = window(period_name, 100.0 - used_percent, reset)
    if not win:
        raise QuotaError("no_quota")

    products = []
    raw_products = cfg.get("productUsage")
    for entry in raw_products if isinstance(raw_products, list) else []:
        if not isinstance(entry, dict):
            continue
        pname = text(entry.get("product"))
        pct = number(entry.get("usagePercent"))
        if pname and pct is not None and 0.0 <= pct <= 100.0:
            products.append({"name": pname, "used_percent": round(pct, 1)})
    products.sort(key=lambda item: (-item["used_percent"], item["name"].casefold()))

    plan = grok_tier_name(data.get("subscriptionTier") or data.get("subscription_tier")) or text(default_plan)
    result = {"plan": plan, "windows": [win]}
    if products:
        result["products"] = products
    return result


def grok_sources():
    """Discover local Grok CLI / CodexRunway / Quosparr OAuth logins."""
    homes = [Path.home() / ".grok"]
    configured = CFG.get("grok_homes")
    if isinstance(configured, list):
        homes += [Path(p).expanduser() for p in configured if isinstance(p, str) and p.strip()]
    files = [h / "auth.json" for h in homes]
    for registry_dir in (Path.home() / ".codex-runway/accounts", Path.home() / ".quosparr/accounts"):
        accounts = read_json(registry_dir / "grok-index.json").get("accounts")
        for account in accounts if isinstance(accounts, list) else []:
            if not isinstance(account, dict):
                continue
            identifier = str(account.get("id") or "")
            if identifier and Path(identifier).name == identifier and identifier not in (".", ".."):
                files.append(registry_dir / identifier / "auth.json")
    found = {}
    targets_by_key = {}
    for path in files:
        auth = read_json(path)
        if not auth:
            continue
        managed = sorted(k for k in auth if k.startswith("https://auth.x.ai::") or k == "https://accounts.x.ai/sign-in")
        if not managed:
            continue
        oauth = [k for k in managed if k.startswith("https://auth.x.ai::")]
        selected = oauth[0] if oauth else managed[0]
        obj = auth.get(selected)
        if not isinstance(obj, dict):
            continue
        key = obj.get("key")
        if not isinstance(key, str) or not key.strip():
            continue
        key = key.strip()
        email = str(obj.get("email") or "").strip()
        user_id = str(obj.get("user_id") or obj.get("principal_id") or "").strip()
        team_id = str(obj.get("team_id") or "").strip()
        issuer = str(obj.get("oidc_issuer") or GROK_DEFAULT_ISSUER).strip()
        client_id = str(obj.get("oidc_client_id") or "").strip()
        if not client_id and "::" in selected:
            client_id = selected.split("::", 1)[1].strip()
        refresh_token = str(obj.get("refresh_token") or "").strip()
        dedup_key = "|".join([issuer.casefold(), (user_id or email).casefold(), (team_id or "personal").casefold()]) if (user_id or email) else fingerprint(key)
        jwt = claims(key)
        expiry = timestamp(obj.get("expires_at")) or timestamp(jwt.get("exp"))
        jwt_plan = grok_tier_name(jwt.get("tier"))
        target = (str(path.resolve()), selected)
        targets = targets_by_key.setdefault(dedup_key, [])
        if target not in targets:
            targets.append(target)
        item = source("grok", "Grok 订阅", key, GROK_BILLING_URL,
                      cache_key=dedup_key,
                      account_id=dedup_key, account=masked_email(email),
                      expiry=expiry, default_plan=jwt_plan,
                      refresh_token=refresh_token, oidc_issuer=issuer,
                      oidc_client_id=client_id, auth_targets=targets)
        prev = found.get(dedup_key)
        if prev is None or (item["expiry"] or 0) > (prev["expiry"] or 0) or (
                (item["expiry"] or 0) == (prev["expiry"] or 0) and refresh_token and not prev.get("refresh_token")):
            found[dedup_key] = item
    for dedup_key, item in found.items():
        item["auth_targets"] = targets_by_key.get(dedup_key, [])
    return list(found.values())


def _persist_grok_auth(auth_targets, access_token, refresh_token, expires_at):
    for path_str, scope_key in auth_targets:
        path = Path(path_str)
        if not path.is_file():
            continue
        lock_path = path.with_name(path.name + ".commit.lock")
        lock_handle = None
        try:
            if lock_path.exists():
                lock_handle = lock_path.open("a")
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
            data = read_json(path)
            entry = data.get(scope_key)
            if not isinstance(entry, dict):
                continue
            entry["key"] = access_token
            if refresh_token:
                entry["refresh_token"] = refresh_token
            if expires_at:
                entry["expires_at"] = expires_at
            write_json(path, data)
        except (OSError, ValueError, TypeError):
            continue
        finally:
            if lock_handle is not None:
                try:
                    lock_handle.close()
                except OSError:
                    pass


def _refresh_grok_token(item):
    refresh_token = str(item.get("refresh_token") or "").strip()
    client_id = str(item.get("oidc_client_id") or "").strip()
    if not refresh_token or not client_id:
        raise QuotaError("token_expired")
    issuer = str(item.get("oidc_issuer") or GROK_DEFAULT_ISSUER).strip().rstrip("/")
    parsed_issuer = urlsplit(issuer)
    # Never send a refresh token to an issuer injected via local auth files.
    if parsed_issuer.scheme != "https" or parsed_issuer.hostname != "auth.x.ai":
        raise QuotaError("token_expired")
    token_url = issuer + GROK_TOKEN_PATH
    data = _http_form_tls13(
        token_url,
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        },
        prefer_system_proxy=True,
    )
    new_access = str(data.get("access_token") or "").strip()
    if not new_access:
        raise QuotaError("invalid_response")
    new_refresh = str(data.get("refresh_token") or "").strip() or refresh_token
    jwt = claims(new_access)
    expires_in = number(data.get("expires_in"))
    new_expiry = (time.time() + expires_in) if (expires_in is not None and expires_in > 0) else timestamp(jwt.get("exp"))
    expires_at = datetime.fromtimestamp(new_expiry, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if new_expiry else None
    item["key"] = new_access
    item["refresh_token"] = new_refresh
    item["expiry"] = new_expiry
    jwt_plan = grok_tier_name(jwt.get("tier"))
    if jwt_plan:
        item["default_plan"] = jwt_plan
    _persist_grok_auth(item.get("auth_targets") or [], new_access, new_refresh, expires_at)
    return new_access


def parse_gemini(data):
    windows = []
    root = data.get("response") or data.get("summary") or data
    groups = root.get("groups") if isinstance(root, dict) else None
    for group in groups if isinstance(groups, list) else []:
        if not isinstance(group, dict):
            continue
        title = text(group.get("displayName") or group.get("name") or "Gemini")
        if "gemini" not in title.casefold():
            continue  # 只保留 Gemini 额度
        buckets = group.get("buckets")
        for bucket in buckets if isinstance(buckets, list) else []:
            if not isinstance(bucket, dict) or bucket.get("disabled") is True:
                continue
            remaining = bucket.get("remaining")
            remaining = remaining if isinstance(remaining, dict) else {}
            fraction = number(bucket.get("remainingFraction", bucket.get("remaining_fraction", remaining.get("remainingFraction"))))
            if fraction is None and remaining.get("case") == "remainingFraction":
                fraction = number(remaining.get("value"))
            label = text(bucket.get("displayName") or bucket.get("name") or bucket.get("window") or "当前周期")
            item = window(title + " · " + label, fraction * 100, bucket.get("resetTime", bucket.get("reset_time"))) if fraction is not None else None
            if item:
                windows.append(item)
    if not windows:
        raise QuotaError("no_quota")
    return {"windows": windows}


def source(kind, title, key="", url="", **extra):
    cache_key = extra.pop("cache_key", key)
    return dict(kind=kind, title=text(title), key=key, url=url,
                cache_id=fingerprint(kind, url, cache_key, extra.get("account_id", ""), extra.get("antigravity", False)), **extra)


def openai_options():
    values = CFG.get("openai")
    values = values if isinstance(values, dict) else {}
    return Path(values.get("admin_key_file") or CONFIG_FILE.parent / "openai-admin-key.txt").expanduser(), values.get("organization_id") or ""


def openai_credit_config(options):
    grant_day = number(options.get("grant_day"))
    grant_day = int(grant_day) if grant_day is not None and 1 <= grant_day <= 28 else 23
    monthly = number(options.get("monthly_credit_usd"))
    monthly = monthly if monthly is not None and monthly > 0 else 100.0
    first_date = text(options.get("first_grant_date") or "")
    first_amount = number(options.get("first_grant_usd"))
    stop_at = number(options.get("stop_at_remaining_usd"))
    stop_at = stop_at if stop_at is not None and stop_at >= 0 else 1.0
    return grant_day, monthly, first_date, first_amount, stop_at


def _month_start(moment, add=0):
    index = moment.month - 1 + add
    return moment.replace(year=moment.year + index // 12, month=index % 12 + 1, day=1,
                          hour=0, minute=0, second=0, microsecond=0)


def openai_grants(options, now=None):
    """每月 grant_day 发放一次额度，每笔在次月月底到期；返回按发放时间排序的列表。"""
    now = time.time() if now is None else now
    grant_day, monthly, first_date, first_amount, _ = openai_credit_config(options)
    if not first_date or first_amount is None:
        return []
    try:
        cursor = datetime.strptime(first_date, "%Y-%m-%d").astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    except ValueError:
        return []
    grants, amount, guard = [], first_amount, 0
    while cursor.timestamp() <= now and guard < 120:
        expiry = _month_start(cursor, 2) - timedelta(seconds=1)
        grants.append({"at": cursor.timestamp(), "amount": float(amount), "expires": expiry.timestamp()})
        cursor = _month_start(cursor, 1) + timedelta(days=grant_day - 1)  # 下个发放日，避免 29–31 日溢出
        amount = monthly
        guard += 1
    return grants


def openai_credit_state(grants, daily, now):
    """累计余额：按天用当日未过期的额度扣减（FIFO）；过期未用部分作废，不再抵扣之后的消费。"""
    levels = [{"amount": g["amount"], "at": g["at"], "expires": g["expires"], "left": g["amount"]}
              for g in grants if isinstance(g, dict) and number(g.get("amount")) is not None]
    levels.sort(key=lambda level: level["at"])
    entries = []
    for entry in daily if isinstance(daily, list) else []:
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            stamp, value = number(entry[0]), number(entry[1])
            if stamp is not None and value is not None and value > 0:
                entries.append((stamp, value))
    for day, spend in sorted(entries):
        owed = spend
        for level in levels:
            if owed <= 0:
                break
            if level["left"] <= 0 or day > level["expires"]:
                continue  # 已过期额度不能抵扣之后的消费
            take = min(level["left"], owed)
            level["left"] -= take
            owed -= take
    active = [level for level in levels if level["at"] <= now <= level["expires"]]
    remaining = sum(level["left"] for level in active)
    granted = sum(level["amount"] for level in active)
    expiry = max((level["expires"] for level in active), default=None)
    return remaining, granted, expiry


def openai_cost_source(key=None):
    path, org = openai_options()
    if key is None:
        key = _resolve_api_key({"api_key_file": str(path)})
    options = CFG.get("openai")
    options = options if isinstance(options, dict) else {}
    grants = openai_grants(options)
    if grants:
        beginning = datetime.fromtimestamp(grants[0]["at"]).replace(hour=0, minute=0, second=0, microsecond=0)
        period = beginning.strftime("%Y-%m-%d")
    else:
        beginning = datetime.now().astimezone().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        period = beginning.strftime("%Y-%m")
    query = {"start_time": int(beginning.timestamp()), "limit": 180}
    url = "https://api.openai.com/v1/organization/costs?" + urlencode(query)
    grant_day, monthly, _, _, stop_at = openai_credit_config(options)
    latest = max((g["at"] for g in grants), default=None)
    return source("openai_costs", "OpenAI API（个人）", key, url, account_id=org,
                  period=period, error="openai_admin_key_required" if not key else None,
                  grants=grants, stop_at_remaining_usd=stop_at, grant_day=grant_day,
                  monthly_credit_usd=monthly, credit_epoch_latest=latest)


def openai_stop_reason(item, row):
    if item["kind"] != "openai_costs":
        return None
    threshold, remaining = number(item.get("stop_at_remaining_usd")), number(row.get("remaining"))
    if threshold is None or threshold < 0 or remaining is None or remaining > threshold:
        return None
    if row.get("unit") not in (None, "USD"):
        return None
    fetched, latest = number(row.get("fetched_at")), number(item.get("credit_epoch_latest"))
    if fetched is not None and latest is not None and latest > fetched:
        return None  # 新一笔额度已发放，恢复一次查询
    return "balance"


def fetch_openai_costs(item):
    total, currency, seen, daily = Decimal("0"), None, set(), []
    url = item["url"]
    headers = {"OpenAI-Organization": item["account_id"]} if item.get("account_id") else {}
    for page in range(4):
        data = http_json(url, item["key"], headers=headers, prefer_system_proxy=True)
        buckets = data.get("data")
        if not isinstance(buckets, list) or not isinstance(data.get("has_more"), bool):
            raise QuotaError("invalid_response")
        for bucket in buckets:
            if not isinstance(bucket, dict) or not isinstance(bucket.get("results"), list):
                raise QuotaError("invalid_response")
            stamp, bucket_sum = number(bucket.get("start_time")), Decimal("0")
            if stamp is None and bucket["results"]:
                raise QuotaError("invalid_response")  # 有金额但缺时间戳会让账目无法按天扣减
            for result in bucket["results"]:
                amount = result.get("amount") if isinstance(result, dict) else None
                if not isinstance(amount, dict) or number(amount.get("value")) is None:
                    raise QuotaError("invalid_response")
                unit = amount.get("currency")
                if not isinstance(unit, str) or len(unit) != 3 or not unit.isalpha():
                    raise QuotaError("invalid_response")
                unit = unit.upper()
                if currency is not None and unit != currency:
                    raise QuotaError("invalid_response")
                currency = unit
                try:
                    value = Decimal(str(amount["value"]))
                    total += value
                    bucket_sum += value
                except InvalidOperation:
                    raise QuotaError("invalid_response") from None
            if stamp is not None:
                daily.append([stamp, float(bucket_sum)])
        if data["has_more"] is False:
            if number(total) is None:
                raise QuotaError("invalid_response")
            return {"spent": float(total), "unit": currency or "USD", "period": item["period"],
                    "daily": daily,
                    "credit_note": "官方账单按日汇总 · 数据可能延迟"}
        cursor = data.get("next_page")
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise QuotaError("invalid_response")
        seen.add(cursor)
        url = item["url"] + "&" + urlencode({"page": cursor})
    raise QuotaError("invalid_response")


def configure_openai_admin_key():
    if not sys.stdin.isatty():
        raise QuotaError("hidden_input_required")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key = getpass.getpass("OpenAI organization Admin Key (hidden): ").strip()
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
        raise QuotaError("hidden_input_required") from None
    if not key:
        raise QuotaError("openai_admin_key_required")
    row = fetch_openai_costs(openai_cost_source(key))
    path, _ = openai_options()
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".openai-admin-", delete=False) as handle:
            name = handle.name
            os.fchmod(handle.fileno(), 0o600)
            handle.write(key)
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)
    return row


def codex_sources():
    homes = [Path.home() / ".codex"]
    if os.environ.get("CODEX_HOME"):
        homes.insert(0, Path(os.environ["CODEX_HOME"]).expanduser())
    configured = CFG.get("codex_homes")
    homes += [Path(p).expanduser() for p in configured if isinstance(p, str)] if isinstance(configured, list) else []
    homes += sorted(Path.home().glob(".codex-openai-account-*"))
    files = [h / "auth.json" for h in homes]
    workspace_names = {}
    registry_dir = Path.home() / ".codex-runway/accounts"
    accounts = read_json(registry_dir / "index.json").get("accounts")
    for account in accounts if isinstance(accounts, list) else []:
        if isinstance(account, dict):
            identifier = str(account.get("id") or "")
            if identifier and Path(identifier).name == identifier and identifier not in (".", ".."):
                path = registry_dir / identifier / "auth.json"
                files.append(path)
                workspace_names[path] = text(account.get("workspaceName"))
    found = {}
    profile_titles = {}
    workspace_titles = {}
    for path in files:
        auth = read_json(path)
        if auth.get("auth_mode") not in (None, "chatgpt"):
            continue
        tokens = auth.get("tokens")
        if not isinstance(tokens, dict) or not isinstance(tokens.get("access_token"), str):
            continue
        key = tokens["access_token"].strip()
        if not key:
            continue
        jwt, access = claims(tokens.get("id_token") or key), claims(key)
        identity = tokens.get("account_id") or ""
        if not isinstance(identity, str):
            continue
        dedup = identity or fingerprint(key)
        if workspace_names.get(path):
            workspace_titles[dedup] = workspace_names[path]
        if path.parent.resolve() == (Path.home() / ".codex-openai-account-2").resolve():
            profile_titles[dedup] = "Codex-2 订阅"
        item = source("codex", "Codex 订阅", key, "https://chatgpt.com/backend-api/wham/usage",
                      account_id=identity, account=masked_email(jwt.get("email")), expiry=timestamp(access.get("exp")))
        profile = access.get("https://api.openai.com/profile")
        email = jwt.get("email") or (profile.get("email") if isinstance(profile, dict) else None)
        if isinstance(email, str) and "@" in email:
            item["account"] = masked_email(email)
            item["account_group"] = fingerprint("codex-email", email.strip().casefold())
        auth_claim = jwt.get("https://api.openai.com/auth")
        plan = auth_claim.get("chatgpt_plan_type") if isinstance(auth_claim, dict) else None
        item["workspace"] = "个人空间" if plan in ("free", "plus", "pro", "prolite") else "工作空间"
        if dedup not in found or (item["expiry"] or 0) > (found[dedup]["expiry"] or 0):
            found[dedup] = item
    for identity, title in workspace_titles.items():
        found[identity]["workspace"] = title
    for identity, title in profile_titles.items():
        found[identity]["title"] = title
    return list(found.values()) or [source("codex", "Codex 订阅", error="not_logged_in")]


def discover_sources():
    items = codex_sources()
    seen = set()
    for entry in _balance_endpoints():
        label = text(entry.get("label") or "Codex")
        title = label if "api" in label.lower() else label + " API"
        url = str(entry.get("url") or "").rstrip("/") + "/" + str(entry.get("path") or "/usage").lstrip("/")
        item = source("balance", title, _resolve_api_key(entry), url)
        if item["cache_id"] not in seen:
            seen.add(item["cache_id"])
            items.append(item)
    for title, marker in [("Codex API", "codex"), ("DeepSeek API", "deepseek")]:
        if not any(i["kind"] == "balance" and marker in i["title"].lower() for i in items):
            items.append(source("balance", title, error="not_configured"))
    if (Path.home() / ".codex-api").is_dir() or CFG.get("openai"):
        items.append(openai_cost_source())
    kimi = CFG.get("kimi")
    kimi = kimi if isinstance(kimi, dict) else {}
    key = _resolve_api_key(dict({"api_key_env": "KIMI_CODE_API_KEY"}, **kimi))
    items.append(source("kimi", "Kimi Code 订阅", key, "https://api.kimi.com/coding/v1/usages"))
    items.extend(grok_sources())
    gemini = CFG.get("gemini")
    gemini = gemini if isinstance(gemini, dict) else {}
    cli = Path.home() / ".local/bin/agy"
    executable = str(cli) if cli.is_file() and os.access(cli, os.X_OK) else shutil.which("agy")
    profiles = gemini.get("antigravity_profiles")
    if executable and isinstance(profiles, list) and profiles:
        for entry in profiles:
            entry = entry if isinstance(entry, dict) else {}
            home = entry.get("home")
            home_path = Path(home).expanduser() if isinstance(home, str) and home.strip() else None
            name = entry.get("name")
            account = text(name) if isinstance(name, str) and name.strip() else antigravity_account(home_path)
            items.append(source("gemini", "Gemini · Antigravity", cli=executable,
                                url="antigravity:" + (str(home_path) if home_path else "default"),
                                home=str(home_path) if home_path else None, account=account))
    elif executable:
        items.append(source("gemini", "Gemini · Antigravity", cli=executable, url="antigravity:default",
                            account=antigravity_account(None)))
    else:
        data = read_json(gemini.get("antigravity_credentials_file") or "~/.gemini/jetski-standalone-oauth-token")
        token = data.get("token")
        if isinstance(token, dict):
            key = token.get("access_token")
            items.append(source("gemini", "Gemini · Antigravity",
                                key if isinstance(key, str) else "", "https://cloudcode-pa.googleapis.com/v1internal:",
                                antigravity=True, expiry=timestamp(token.get("expiry")),
                                account=masked_email(claims(data.get("id_token") or "").get("email"))))
    if not any(i["kind"] == "gemini" for i in items):
        items.append(source("gemini", "Gemini · Antigravity", error="not_logged_in"))
    return items


def antigravity_account(home=None):
    base = Path(home).expanduser() if home else Path.home()
    for path in (base / ".gemini/antigravity-cli/antigravity-oauth-token",
                 base / ".gemini/jetski-standalone-oauth-token"):
        data = read_json(path)
        email = text(data.get("id_token_email") or "")
        if not email:
            token = data.get("token") if isinstance(data.get("token"), dict) else {}
            email = text(claims(data.get("id_token") or token.get("id_token") or "").get("email"))
        if email:
            return masked_email(email)
    return ""


def fetch_antigravity_cli(executable, home=None):
    # The official CLI owns Keychain authentication. Block browser launch during polling.
    with tempfile.TemporaryDirectory(prefix="cc-token-agy-") as temporary:
        directory = Path(temporary)
        for name in ("open", "xdg-open", "sensible-browser"):
            launcher = directory / name
            launcher.write_text("#!/bin/sh\nexit 1\n")
            launcher.chmod(0o700)
        env = dict(os.environ)
        if home:
            env["HOME"] = str(Path(home).expanduser())
        env["PATH"] = str(directory) + ":" + env.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
        env["BROWSER"] = str(directory / "open")
        process = None
        try:
            process = subprocess.Popen([executable, "--print", "/usage", "--output-format", "json",
                                        "--print-timeout", "20s"], cwd=directory, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, start_new_session=True)
            output, _ = process.communicate(timeout=CLI_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            raise QuotaError("network_error") from None
        finally:
            if process is not None:
                # Kill only this query's private process group, including CLI helpers.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    process.wait(timeout=2)
        if process.returncode:
            raise QuotaError("cli_error")
        try:
            report = json.loads(output)
        except ValueError:
            raise QuotaError("invalid_response") from None
        if not isinstance(report, dict) or report.get("status") != "SUCCESS":
            raise QuotaError("cli_error")
        command = report.get("command")
        if not isinstance(command, dict) or command.get("name") != "usage" or not isinstance(command.get("data"), dict):
            raise QuotaError("invalid_response")
        return parse_gemini(command["data"])


def fetch_source(item):
    if item.get("error"):
        raise QuotaError(item["error"])
    if item.get("cli"):
        return fetch_antigravity_cli(item["cli"], item.get("home"))
    if not item["key"]:
        raise QuotaError("not_configured")
    if item["kind"] == "openai_costs":
        return fetch_openai_costs(item)
    if item["kind"] == "grok":
        refreshed = False
        if item.get("expiry") is not None and item["expiry"] <= time.time() + 30:
            _refresh_grok_token(item)
            refreshed = True
        try:
            payload = http_json_tls13(item["url"], item["key"], headers=GROK_HEADERS, prefer_system_proxy=True)
        except QuotaError as exc:
            if str(exc) == "auth_error" and not refreshed and item.get("refresh_token") and item.get("oidc_client_id"):
                _refresh_grok_token(item)
                payload = http_json_tls13(item["url"], item["key"], headers=GROK_HEADERS, prefer_system_proxy=True)
            else:
                raise
        return parse_grok(payload, default_plan=item.get("default_plan", ""))
    if item.get("expiry") is not None and item["expiry"] <= time.time() + 30:
        raise QuotaError("token_expired")
    if item["kind"] == "balance":
        remaining, limit, unit = _parse_balance_payload(http_json(item["url"], item["key"]))
        if remaining is None:
            raise QuotaError("no_balance_field")
        return {"remaining": remaining, "limit": limit, "unit": unit}
    if item["kind"] == "codex":
        headers = {"ChatGPT-Account-Id": item["account_id"]} if item.get("account_id") else {}
        return parse_codex(http_json(item["url"], item["key"], headers=headers), item.get("account_id", ""))
    if item["kind"] == "kimi":
        return parse_kimi(http_json(item["url"], item["key"]))
    assist = http_json(item["url"] + "loadCodeAssist", item["key"], {"metadata": {"ideType": "ANTIGRAVITY", "pluginType": "GEMINI"}})
    tier = assist.get("paidTier") or assist.get("currentTier") or {}
    tier = tier if isinstance(tier, dict) else {}
    project = assist.get("cloudaicompanionProject")
    if isinstance(project, dict):
        project = project.get("id")
    if not isinstance(project, str) or not project.strip():
        raise QuotaError("no_project")
    endpoint = "https://daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary"
    result = parse_gemini(http_json(endpoint, item["key"], {"project": project}))
    result["plan"] = text(tier.get("name") or tier.get("id"))
    return result


def cached_row(item, cache, error, now, max_age=3600, allow_future=False):
    row = {key: item[key] for key in ("kind", "title", "account", "account_group", "workspace") if key in item}
    row.update(error=error, windows=[])
    old = cache.get(item["cache_id"])
    age = now - (number(old.get("fetched_at")) or 0) if isinstance(old, dict) else -1
    if (not item.get("no_cache") and error != "account_mismatch" and isinstance(old, dict)
            and age <= max_age and (age >= 0 or allow_future)):
        windows = old.get("windows")
        for raw in windows if isinstance(windows, list) else []:
            if not isinstance(raw, dict):
                continue
            parsed = window(raw.get("name"), raw.get("remaining"), raw.get("reset"))
            if parsed and parsed["reset"] is not None and parsed["reset"] > now:
                if raw.get("headline") is False:
                    parsed["headline"] = False
                if number(raw.get("count")) is not None and number(raw.get("limit")) is not None:
                    parsed.update(count=number(raw["count"]), limit=number(raw["limit"]))
                row["windows"].append(parsed)
        if item["kind"] == "balance" and number(old.get("remaining")) is not None:
            row.update(remaining=number(old["remaining"]), limit=number(old.get("limit")), unit=text(old.get("unit")))
        if item["kind"] == "openai_costs" and old.get("period") == item.get("period"):
            if number(old.get("spent")) is not None:
                row.update(spent=number(old["spent"]), unit=text(old.get("unit")), period=old["period"],
                           credit_note=text(old.get("credit_note")))
            for key in ("daily", "remaining", "limit", "expires"):
                if old.get(key) is not None:
                    row[key] = old[key]
        if item["kind"] == "codex" and number(old.get("credits")) is not None:
            row["credits"] = number(old["credits"])
        if item["kind"] == "codex" and old.get("credit_note") == "额度未设上限":
            row["credit_note"] = old["credit_note"]
        if item["kind"] == "grok" and isinstance(old.get("products"), list):
            products = []
            for entry in old["products"]:
                if isinstance(entry, dict) and text(entry.get("name")) and number(entry.get("used_percent")) is not None:
                    products.append({"name": text(entry["name"]), "used_percent": number(entry["used_percent"])})
            if products and row["windows"]:
                row["products"] = products
        if row["windows"] or "remaining" in row or "spent" in row or "credits" in row or "credit_note" in row:
            row.update(stale=True, fetched_at=number(old.get("fetched_at")), plan=text(old.get("plan")))
    return row


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".quota-", delete=False) as handle:
            name = handle.name
            os.fchmod(handle.fileno(), 0o600)
            json.dump(value, handle, ensure_ascii=False, allow_nan=False)
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def polling_active(now):
    local = datetime.fromtimestamp(now)
    return local.weekday() < 5 and 9 <= local.hour < 22


MANUAL_REFRESH_REASONS = {"MenuAction"}
PASSIVE_REFRESH_REASONS = {"RefreshAllMenu", "RefreshAllURLScheme", "URLScheme"}
BACKGROUND_REFRESH_DEBOUNCE = 8


def collect(manual=False, render_only=False, refreshing=False):
    # Serialize manual and scheduled runs so they share cache and rate-limit state.
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with CACHE_FILE.with_suffix(".lock").open("a") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return collect_locked(manual=manual, render_only=render_only, refreshing=refreshing)


def spawn_background_refresh():
    """点刷新时立刻返回菜单，真正的查询交给后台进程，避免 SwiftBar 取消长查询。"""
    path = CACHE_FILE.parent / "refresh.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        existed = path.exists()
        handle = path.open("a")
    except OSError:
        return False
    try:
        os.fchmod(handle.fileno(), 0o600)
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False  # 已有后台刷新在跑
        if existed:
            last = number(path.stat().st_mtime)
            if last is not None and time.time() - last < BACKGROUND_REFRESH_DEBOUNCE:
                return False  # 刚请求过，合并连点
        path.touch()
    finally:
        handle.close()
    try:
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--background-refresh"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
        return True
    except OSError:
        return False


def background_refresh():
    path = CACHE_FILE.parent / "refresh.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a")
    except OSError:
        return 0
    try:
        os.fchmod(handle.fileno(), 0o600)
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        collect(manual=True)
    finally:
        handle.close()
    try:
        subprocess.run(["/usr/bin/open", "-g", "swiftbar://refreshallplugins"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass
    return 0


def collect_locked(manual=False, render_only=False, refreshing=False):
    items = discover_sources()
    saved = read_json(CACHE_FILE)
    cache = saved.get("sources") or {}
    cache = cache if isinstance(cache, dict) else {}
    polls = saved.get("polls") or {}
    polls = polls if isinstance(polls, dict) else {}
    now = time.time()
    active = manual or polling_active(now)
    next_polls = {}

    def fetch(item):
        identifier = item["cache_id"]
        previous = polls.get(identifier)
        previous = previous if isinstance(previous, dict) else {}
        old = cache.get(identifier)
        old = old if isinstance(old, dict) else {}
        if openai_stop_reason(item, old):
            next_polls[identifier] = previous
            # Preserve the stopped month's bill even if the system clock rolls back.
            row = cached_row(item, cache, "polling_paused", now, max_age=math.inf, allow_future=True)
            row.pop("error", None)
            row.pop("stale", None)
            return row
        attempted = number(previous.get("attempted_at")) or number(old.get("fetched_at"))
        error = previous.get("error")
        interval = RATE_LIMIT_INTERVAL if error == "rate_limited" else POLL_INTERVAL
        # Only explicit refresh bypasses the schedule; HTTP 429 cooldown still applies.
        due = False if render_only else ((manual and error != "rate_limited") or attempted is None or now - attempted >= interval)
        if not active or not due:
            next_polls[identifier] = previous
            max_age = 7 * 86400 if not error and item["kind"] in ("balance", "openai_costs") else 3600
            row = cached_row(item, cache, error or "polling_paused", now, max_age=max_age)
            if not active:
                row["paused"] = True
                row["error"] = "polling_paused"
            elif not error:
                row.pop("error", None)
                row.pop("stale", None)
                row["cached"] = True
                if render_only and refreshing:
                    row["refreshing"] = True
                if "fetched_at" not in row:
                    row["error"] = "polling_wait"
            return row
        attempt = {"attempted_at": now}
        next_polls[identifier] = attempt
        try:
            row = {key: item[key] for key in ("kind", "title", "account", "account_group", "workspace") if key in item}
            row.update(fetch_source(item))
            row["fetched_at"] = time.time()
            return row
        except QuotaError as exc:
            attempt["error"] = str(exc)
            return cached_row(item, cache, str(exc), now)
        except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError):
            attempt["error"] = "invalid_response"
            return cached_row(item, cache, "invalid_response", now)

    with ThreadPoolExecutor(max_workers=max(1, min(12, len(items)))) as pool:
        rows = list(pool.map(fetch, items))
    next_cache = {}
    for item, row in zip(items, rows):
        if item["kind"] == "openai_costs":
            row.update(stop_at_remaining_usd=number(item.get("stop_at_remaining_usd")),
                       grant_day=number(item.get("grant_day")),
                       monthly_credit_usd=number(item.get("monthly_credit_usd")))
            daily = row.get("daily")
            if isinstance(daily, list) and item.get("grants"):
                remaining, granted, expiry = openai_credit_state(item["grants"], daily, time.time())
                row.update(remaining=remaining, limit=granted, expires=expiry)
            stopped = openai_stop_reason(item, row)
            if stopped:
                row.update(query_stopped=stopped, period=item["period"])
        if item.get("no_cache"):
            continue
        if not row.get("error") or row.get("stale"):
            next_cache[item["cache_id"]] = {key: value for key, value in row.items()
                                          if key not in ("error", "stale", "cache_error", "cached", "paused")}
    try:
        write_json(CACHE_FILE, {"version": 1, "sources": next_cache, "polls": next_polls})
    except (OSError, ValueError):
        for row in rows:
            row["cache_error"] = True
    return rows


ERRORS = {"not_configured": "未配置额度来源", "not_logged_in": "未找到登录信息",
          "token_expired": "登录已过期 · 请在原 Agent 重新登录",
          "auth_error": "登录无效 · 请在原 Agent 重新登录", "access_denied": "无权读取额度",
          "rate_limited": "查询限频 · 至少 1 小时后重试", "network_error": "连接失败 · 等待下次查询",
          "polling_paused": "非查询时段 · 工作日 09:00–22:00 查询",
          "polling_wait": "等待下次查询 · 每 10 分钟一次",
          "cli_error": "客户端额度读取失败 · 请在原 Agent 查看状态",
          "invalid_response": "额度响应异常", "no_quota": "服务未返回可读取额度",
          "no_balance_field": "服务未返回余额", "account_mismatch": "账号不匹配 · 已停止展示",
          "https_required": "额度接口必须使用 HTTPS", "invalid_credentials": "凭据格式异常",
          "redirect_refused": "额度接口重定向 · 已停止查询", "no_project": "缺少有效订阅项目 · 请在原 Agent 核对登录",
          "unsupported_endpoint": "当前登录不支持该额度接口",
          "openai_admin_key_required": "待配置组织 Admin Key · 普通 API Key 无查询权限",
          "hidden_input_required": "请在本机终端隐藏输入 Admin Key"}


def percent(value):
    if 0 < value < 1:
        return "<1%"
    if 99 < value < 100:
        return "99+%"
    return "%g%%" % round(value, 1)


def palette():
    appearance = os.environ.get("OS_APPEARANCE", "").lower()
    if appearance not in ("dark", "light"):
        try:
            result = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                                    capture_output=True, text=True, timeout=2)
            appearance = "dark" if "dark" in result.stdout.lower() else "light"
        except (OSError, subprocess.SubprocessError):
            appearance = "dark"
    if appearance == "dark":
        return {"primary": "#F2F4F7", "secondary": "#C7D0D9", "good": "#72DBAD",
                "warning": "#F2C35E", "danger": "#FF9191", "accent": "#93C5FD"}
    return {"primary": "#172B4D", "secondary": "#34445D", "good": "#126647",
            "warning": "#8A5100", "danger": "#B42318", "accent": "#185ABD"}


def color(value, colors):
    return colors["danger"] if value <= 10 else colors["warning"] if value <= 25 else colors["good"]


def progress(value):
    filled = max(0, min(14, round(value * 14 / 100)))
    return "▰" * filled + "▱" * (14 - filled)


def reset_label(reset, now):
    if reset is None:
        return "重置时间未知"
    if reset <= now:
        return "已到重置时间 · 等待刷新"
    minutes = math.ceil((reset - now) / 60)
    if minutes >= 1440:
        span = "%d 天 %d 小时" % (minutes // 1440, minutes % 1440 // 60)
    elif minutes >= 60:
        span = "%d 小时 %d 分" % (minutes // 60, minutes % 60)
    else:
        span = "%d 分钟" % minutes
    return span + "后重置 · " + datetime.fromtimestamp(reset).strftime("%m-%d %H:%M")


def quota_label(name):
    name = text(name)
    model, separator, period = name.rpartition(" · ")
    if not separator:
        model, period = "", name
    for suffix, label in [("five hour limit remaining", "5 小时"), ("five hour limit", "5 小时"),
                          ("5 hours", "5 小时"), ("5 hour", "5 小时"),
                          ("weekly limit remaining", "每周"), ("weekly limit", "每周"), ("weekly", "每周")]:
        if period.casefold() == suffix or period.casefold().endswith(" " + suffix):
            prefix = period[:-len(suffix)].strip()
            if prefix and model and prefix.casefold() != model.casefold():
                return name
            model = model or prefix
            model = {"Gemini Models": "Gemini", "Claude and GPT models": "Claude / GPT"}.get(model, model)
            return label + (" · " + model if model else "")
    return name


def render(rows, now=None):
    now = time.time() if now is None else now
    colors = palette()
    primary = " color=" + colors["primary"]
    secondary = " color=" + colors["secondary"]
    warning = " color=" + colors["warning"]
    headline = []
    for kind, name in [("codex", "Codex"), ("kimi", "Kimi")]:
        row = next((r for r in rows if r["kind"] == kind and (not r.get("error") or r.get("stale")) and r.get("windows")), None)
        if row:
            current = [w for w in row["windows"] if w.get("headline", True)
                       and (w.get("reset") is None or w["reset"] > now)]
            if current:
                headline.append(name + " " + percent(min(w["remaining"] for w in current)))
    print((" · ".join(headline) or "AI 额度") + " | sfimage=gauge.with.dots.needle.50.percent")
    print("---\nAI 账户与额度 | size=12" + secondary)
    plans = {"prolite": "Pro", "pro": "Pro", "team": "Business", "plus": "Plus"}
    groups = {}
    for row in rows:
        group = row.get("account_group") if row["kind"] == "codex" else None
        if group:
            groups.setdefault(group, []).append(row)
    ordered = []
    seen = set()
    for row in rows:
        group = row.get("account_group") if row["kind"] == "codex" else None
        if group and len(groups[group]) > 1:
            if group not in seen:
                ordered.append(groups[group])
                seen.add(group)
        else:
            ordered.append([row])
    sections = {"balance": 0, "openai_costs": 0, "codex": 0, "kimi": 0, "grok": 0, "gemini": 0}
    headings = [("全部额度", "gauge"), ("订阅额度", "person.crop.circle"),
                ("其他额度", "gauge")]
    ordered.sort(key=lambda members: sections.get(members[0]["kind"], 2))
    previous_section = None
    for members in ordered:
        print("---")
        section = sections.get(members[0]["kind"], 3)
        if section != previous_section:
            label, icon = headings[section]
            print(label + " | size=14 font=HelveticaNeue-Bold sfimage=" + icon + " color=" + colors["accent"])
            previous_section = section
        if len(members) > 1:
            print(text(members[0]["title"] + " · " + members[0].get("account", "")) + " | size=12 font=HelveticaNeue-Bold" + primary)
        for row in members:
            render_row(row, now, colors, plans, grouped=len(members) > 1)
    print("---\n刷新额度 | refresh=true" + primary)
    print("设置 | bash=/usr/bin/open param1=-t param2=" + shlex.quote(str(CONFIG_FILE)) + " terminal=false" + primary)
    print("退出 | bash=/usr/bin/osascript param1=-e param2=" + shlex.quote('quit app "SwiftBar"') + " terminal=false" + primary)
    if any(row.get("cache_error") for row in rows):
        print("缓存保存失败 · 当前额度已读取 | size=11" + warning)
    print("自动查询：工作日 09:00–22:00 · 每 10 分钟查询 | size=11" + secondary)
    print(datetime.fromtimestamp(now).strftime("菜单更新于 %H:%M:%S") + " | size=11" + secondary)


def render_row(row, now, colors, plans, grouped=False):
    primary = " trim=false color=" + colors["primary"]
    secondary = " trim=false color=" + colors["secondary"]
    warning = " trim=false color=" + colors["warning"]
    title_indent = "\u3000" if grouped else ""
    indent = "\u3000" * (2 if grouped else 1)
    title = row.get("workspace", "工作空间") if grouped else row["title"]
    if row.get("plan"):
        title += " · " + plans.get(row["plan"], row["plan"])
    if row.get("account") and not grouped:
        title += " · " + row["account"]
    print(title_indent + text(title) + " | size=" + ("11 font=HelveticaNeue-Medium" if grouped else "12 font=HelveticaNeue-Bold") + primary)
    if row.get("query_stopped"):
        if row["query_stopped"] == "balance":
            message = "余额不足 · 已停止查询"
        elif row["query_stopped"] == "exhausted":
            message = "本月额度已用尽"
        else:
            amount = number(row.get("stop_query_at_usd"))
            message = "本月已达 $%g" % amount if amount is not None else "已停止查询"
        print(indent + message + " · 已停止查询 | size=11" + warning)
        if row.get("fetched_at"):
            print(indent + datetime.fromtimestamp(row["fetched_at"]).strftime("%m-%d %H:%M 账单数据") + " | size=11" + secondary)
    elif row.get("error"):
        message = ERRORS.get(row["error"], "额度暂不可用")
        if row["kind"] == "openai_costs" and row["error"] in ("auth_error", "access_denied"):
            message = "Admin Key 无效或无权读取组织费用"
        if row.get("stale"):
            message += " · " + datetime.fromtimestamp(row["fetched_at"]).strftime("%H:%M") + " 旧数据"
        print(indent + text(message) + " | size=11" + warning)
    elif row.get("cached") and row.get("fetched_at"):
        if row.get("refreshing"):
            message = datetime.fromtimestamp(row["fetched_at"]).strftime("后台刷新中 · 上次 %H:%M 数据")
        else:
            message = datetime.fromtimestamp(row["fetched_at"]).strftime("%m-%d %H:%M 数据 · 等待下次查询")
        print(indent + message + " | size=11" + secondary)
    if "remaining" in row:
        currency = {"USD": "$", "CNY": "¥", "EUR": "€"}.get(row.get("unit"), text(row.get("unit")) + " ")
        label = currency + format(row["remaining"], ",.2f")
        cap = number(row.get("limit"))
        if cap is not None and cap > 0:
            label += " / " + currency + format(cap, ",.0f")
        print(indent + "余额  " + label + " | size=13 font=Menlo" + primary)
        if cap is not None and cap > 0:
            left = max(0, min(100, row["remaining"] * 100 / cap))
            print(indent + progress(left) + "  " + percent(left) + " 剩余 | font=Menlo size=10 trim=false color=" + color(left, colors))
    if "spent" in row:
        currency = {"USD": "$", "CNY": "¥", "EUR": "€"}.get(row.get("unit"), text(row.get("unit")) + " ")
        if row.get("query_stopped"):
            label = "上次账单"
        elif row["kind"] == "openai_costs":
            label = "累计已花费"
        else:
            label = "本月已花费"
        print(indent + label + "  " + currency + format(row["spent"], ",.2f") + " | size=13 font=Menlo" + primary)
    if row["kind"] == "openai_costs":
        rule = []
        grant_day, monthly = number(row.get("grant_day")), number(row.get("monthly_credit_usd"))
        if grant_day and monthly:
            rule.append("每月%g日发 $%g" % (grant_day, monthly))
        expiry = number(row.get("expires"))
        if expiry:
            rule.append(datetime.fromtimestamp(expiry).strftime("%m/%d 到期"))
        threshold = number(row.get("stop_at_remaining_usd"))
        if threshold is not None and threshold >= 0:
            rule.append("剩余 ≤$%g 停查" % threshold)
        if row.get("query_stopped"):
            rule.append("新额度到账后自动恢复")
        if rule:
            print(indent + " · ".join(rule) + " | size=11" + secondary)
    windows = sorted(row.get("windows", []), key=lambda item: not text(item["name"]).rsplit(" · ", 1)[-1].casefold().startswith(
        ("5 小时", "5 hour", "five hour")))
    if row["kind"] == "gemini":
        model_groups = {}
        for item in row.get("windows", []):
            label = quota_label(item["name"])
            period, separator, model = label.partition(" · ")
            if not separator or period not in ("5 小时", "每周"):
                model, period = "", label
            model_groups.setdefault(model, []).append((item, period))
        windows = [(item, period, model) for model, items in model_groups.items()
                   for item, period in sorted(items, key=lambda entry: entry[1] != "5 小时")]
    else:
        windows = [(item, quota_label(item["name"]), "") for item in windows]
    if row["kind"] == "gemini" and windows:
        bits = []
        for item, label, model in windows:
            period = label.split(" · ")[0] if " · " in label else label
            short = {"5 小时": "5h", "每周": "周"}.get(period)
            bits.append((short or label) + " " + percent(item["remaining"]))
        print(indent + " · ".join(bits) + " | size=12 trim=false color=" + color(min(entry[0]["remaining"] for entry in windows), colors))
    previous_model = None
    for item, label, model in (windows if row["kind"] != "gemini" else []):
        if model and model != previous_model:
            print(indent + model + " | size=12 font=HelveticaNeue-Medium" + primary)
        previous_model = model
        window_indent = indent + ("\u3000" if model else "")
        if item.get("reset") is not None and item["reset"] <= now:
            print(window_indent + label + " · 已到重置时间，等待刷新 | size=11" + warning)
            continue
        label = label + "\u3000" + percent(item["remaining"]) + " 剩余"
        if "count" in item:
            label += " · %g/%g" % (item["count"], item["limit"])
        print(window_indent + label + " | size=12 trim=false color=" + color(item["remaining"], colors))
        print(window_indent + progress(item["remaining"]) + "  " + reset_label(item["reset"], now) + " | size=10" + secondary)
    if "credits" in row and row["credits"] > 0:
        print(indent + "额外积分  %g" % row["credits"] + " | size=11" + primary)
    if row["kind"] == "grok" and isinstance(row.get("products"), list) and row["products"]:
        parts = [text(p["name"]) + " " + percent(p["used_percent"]) + " 已用"
                 for p in row["products"] if isinstance(p, dict) and text(p.get("name")) and number(p.get("used_percent")) is not None]
        if parts:
            print(indent + " · ".join(parts) + " | size=11" + secondary)
    if row.get("credit_note"):
        print(indent + text(row["credit_note"]) + " | size=11" + primary)
    if not row.get("error") and not row.get("windows") and row.get("credits") == 0:
        print(indent + "额外积分  0 · 服务未返回周期额度 | size=11" + primary)


# MARK: - Local token usage statistics

USAGE_CACHE_FILE = CONFIG_FILE.parent / "usage-cache.json"
USAGE_SNAPSHOT_FILE = CONFIG_FILE.parent / "usage-snapshot.json"
USAGE_TAIL_IDS = 64


def _usage_empty():
    return {"input": 0, "cached": 0, "output": 0, "reasoning": 0, "total": 0, "requests": 0}


def _usage_prefix(path):
    try:
        with path.open("rb") as handle:
            return hashlib.sha1(handle.read(4096)).hexdigest()
    except OSError:
        return None


def _usage_json(raw):
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else None
    except (ValueError, TypeError):
        return None


def _usage_iso_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _usage_day(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d") if timestamp else None


def _usage_hourly(entry):
    keep = {_usage_day(time.time()), _usage_day(time.time() - 86400)}
    hourly = entry.get("hourly") if isinstance(entry.get("hourly"), dict) else {}
    return {day: bucket for day, bucket in hourly.items() if day in keep and isinstance(bucket, list)}


def _usage_hour_add(hourly, timestamp, total):
    if not timestamp:
        return
    day = _usage_day(timestamp)
    if not day:
        return
    bucket = hourly.setdefault(day, [0] * 24)
    if len(bucket) != 24:
        hourly[day] = bucket = [0] * 24
    bucket[datetime.fromtimestamp(timestamp).hour] += int(total or 0)


def _usage_add(days, cutoff_day, timestamp, input_tokens=0, cached=0, output=0, reasoning=0, total=None):
    day = _usage_day(timestamp)
    if not day or day < cutoff_day:
        return
    bucket = days.setdefault(day, _usage_empty())
    bucket["input"] += int(input_tokens or 0)
    bucket["cached"] += int(cached or 0)
    bucket["output"] += int(output or 0)
    bucket["reasoning"] += int(reasoning or 0)
    bucket["total"] += int(total if total is not None else (input_tokens or 0) + (output or 0))
    bucket["requests"] += 1


def _usage_homes():
    home = Path.home()
    specs = []

    def add(kind, name, root):
        root = Path(root).expanduser()
        if root.is_dir():
            specs.append({"id": kind + ":" + str(root), "kind": kind, "name": name, "home": root})

    codex_names = {
        ".codex": "Codex",
        ".codex-openai-account-1": "Codex-1",
        ".codex-openai-account-2": "Codex-2",
        ".codex-api": "Codex-API",
        ".codex-sub2api": "Codex-sub2api",
    }
    codex_homes = [home / ".codex"]
    configured = CFG.get("codex_homes")
    if isinstance(configured, list):
        codex_homes += [Path(p).expanduser() for p in configured if isinstance(p, str)]
    codex_homes += sorted(home.glob(".codex-openai-account-*"))
    codex_homes += [home / ".codex-api", home / ".codex-sub2api"]
    for path in sorted(home.glob(".codex*")):
        if path.is_dir() and (path / "sessions").is_dir():
            codex_homes.append(path)
    seen = set()
    for path in codex_homes:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not (resolved / "sessions").is_dir():
            continue
        seen.add(resolved)
        add("codex", codex_names.get(path.name, "Codex · " + path.name.removeprefix(".codex-")), resolved)

    claude_homes = [home / ".claude"]
    claude_homes += sorted(home.glob(".claude-*"))
    seen = set()
    for path in claude_homes:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not (resolved / "projects").is_dir():
            continue
        seen.add(resolved)
        name = "Claude Code" if path.name == ".claude" else "Claude Code · " + path.name.removeprefix(".claude-")
        add("claude", name, resolved)

    add("agy", "Antigravity", home / ".gemini/antigravity-cli/brain")
    profile_root = home / ".config/ai-config/private/agy-profiles"
    for profile in sorted(profile_root.glob("*")):
        add("agy", "Antigravity · " + profile.name, profile / ".gemini/antigravity-cli/brain")

    unique = []
    seen = set()
    for spec in specs:
        if spec["id"] not in seen:
            seen.add(spec["id"])
            unique.append(spec)
    return unique


def _usage_files(spec):
    root = spec["home"]
    kind = spec["kind"]
    if kind == "codex":
        for path in (root / "sessions").glob("**/rollout-*.jsonl"):
            yield path
    elif kind == "claude":
        for path in (root / "projects").glob("**/*.jsonl"):
            yield path
    elif kind == "agy":
        for path in root.glob("**/transcript.jsonl"):
            if "transcript_full" not in path.parts:
                yield path


def _usage_scan_codex(path, entry, cutoff_day, sessions):
    days = entry.setdefault("days", {})
    session_id = entry.get("session_id") if isinstance(entry.get("session_id"), str) else ""
    if not session_id:
        try:
            with path.open("rb") as head:
                first = head.readline()
            meta = _usage_json(first)
            payload = meta.get("payload") if meta and isinstance(meta.get("payload"), dict) else {}
            value = payload.get("id")
            if isinstance(value, str) and value:
                session_id = value
        except OSError:
            pass
    if not session_id:
        session_id = str(path)
    model = entry.get("model") if isinstance(entry.get("model"), str) else ""
    last_total = entry.get("last_total") if isinstance(entry.get("last_total"), dict) else None
    offset = int(entry.get("offset") or 0)
    state = path.stat()
    if state.st_size == offset and entry.get("mtime") == state.st_mtime:
        entry["mtime"] = state.st_mtime
        return entry
    prefix = _usage_prefix(path)
    rewritten = entry.get("prefix") is not None and prefix is not None and entry["prefix"] != prefix
    reset = state.st_size < offset or rewritten
    # A rebuilt rollout may restart ordinals below the old maximum.
    if reset:
        days, offset, last_total = {}, 0, None
        entry["last"] = 0
        sessions.pop(session_id, None)
    hourly = {} if reset else _usage_hourly(entry)
    position = offset
    with path.open("rb") as handle:
        handle.seek(offset)
        for raw in handle:
            if not raw.endswith(b"\n"):
                break
            position += len(raw)
            if b'"token_count"' in raw:
                obj = _usage_json(raw)
                if obj is None:
                    continue
                payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
                if obj.get("type") == "event_msg" and payload.get("type") == "token_count":
                    info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                    last = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else None
                    total = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else None
                    if last is None and total is not None and last_total is not None:
                        last = {key: max(0, int(total.get(key) or 0) - int(last_total.get(key) or 0))
                                for key in set(total) | set(last_total)}
                    ordinal = obj.get("ordinal")
                    duplicate = isinstance(ordinal, int) and isinstance(sessions.get(session_id), int) \
                        and ordinal <= sessions[session_id]
                    if isinstance(last, dict) and not duplicate:
                        input_tokens = int(last.get("input_tokens") or 0)
                        cached = int(last.get("cached_input_tokens") or 0)
                        output = int(last.get("output_tokens") or 0)
                        reasoning = int(last.get("reasoning_output_tokens") or 0)
                        timestamp = _usage_iso_timestamp(obj.get("timestamp"))
                        # Codex input_tokens already includes cached_input_tokens
                        # (total_tokens = input_tokens + output_tokens), so cached
                        # is reported separately but must not be added again.
                        _usage_add(days, cutoff_day, timestamp, input_tokens, cached, output, reasoning,
                                   total=input_tokens + output)
                        _usage_hour_add(hourly, timestamp, input_tokens + output)
                        entry["last"] = max(entry.get("last") or 0, timestamp or 0)
                    if isinstance(ordinal, int):
                        sessions[session_id] = max(sessions.get(session_id, -1), ordinal)
                    if total is not None:
                        last_total = total
            elif b'"turn_context"' in raw:
                obj = _usage_json(raw)
                if obj is None:
                    continue
                payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
                value = payload.get("model")
                if isinstance(value, str) and value.strip():
                    model = value.strip()
    entry["offset"] = position
    entry["mtime"] = state.st_mtime
    entry["prefix"] = prefix
    entry["days"] = days
    entry["hourly"] = hourly
    entry["session_id"] = session_id
    entry["model"] = model
    entry["last_total"] = last_total
    return entry


def _usage_claude_family(model):
    value = str(model or "").casefold()
    if "deepseek" in value:
        return "deepseek"
    if "kimi" in value or value.startswith("k3") or value.startswith("k2"):
        return "kimi"
    return "claude"


def _usage_scan_claude(path, entry, cutoff_day):
    days = entry.setdefault("days", {})
    family_days = entry.get("family_days") if isinstance(entry.get("family_days"), dict) else {}
    family_last = entry.get("family_last") if isinstance(entry.get("family_last"), dict) else {}
    offset = int(entry.get("offset") or 0)
    state = path.stat()
    if state.st_size == offset and entry.get("mtime") == state.st_mtime:
        entry["mtime"] = state.st_mtime
        return entry
    prefix = _usage_prefix(path)
    rewritten = entry.get("prefix") is not None and prefix is not None and entry["prefix"] != prefix
    reset = state.st_size < offset or rewritten
    if reset:
        days, offset, family_days, family_last = {}, 0, {}, {}
        entry["last"] = 0
    hourly = {} if reset else _usage_hourly(entry)
    family_hourly = {} if reset else (entry.get("family_hourly") if isinstance(entry.get("family_hourly"), dict) else {})
    recent = [] if rewritten else (entry.get("recent_ids") if isinstance(entry.get("recent_ids"), list) else [])
    position = offset
    with path.open("rb") as handle:
        handle.seek(offset)
        for raw in handle:
            if not raw.endswith(b"\n"):
                break
            position += len(raw)
            if b'"usage"' not in raw:
                continue
            obj = _usage_json(raw)
            if obj is None or obj.get("type") != "assistant":
                continue
            message = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            usage = message.get("usage")
            if not isinstance(usage, dict):
                continue
            family = _usage_claude_family(message.get("model"))
            message_id = message.get("id") or obj.get("uuid") or obj.get("requestId")
            message_id = str(message_id) if message_id else hashlib.sha1(raw).hexdigest()
            if message_id in recent:
                continue
            recent = (recent + [message_id])[-USAGE_TAIL_IDS:]
            timestamp = _usage_iso_timestamp(obj.get("timestamp")) or state.st_mtime
            input_tokens = int(usage.get("input_tokens") or 0)
            cache_creation = int(usage.get("cache_creation_input_tokens") or 0)
            cache_read = int(usage.get("cache_read_input_tokens") or 0)
            output = int(usage.get("output_tokens") or 0)
            details = usage.get("output_tokens_details") if isinstance(usage.get("output_tokens_details"), dict) else {}
            reasoning = int(details.get("thinking_tokens") or 0)
            total_input = input_tokens + cache_creation + cache_read
            _usage_add(days, cutoff_day, timestamp, total_input, cache_read, output, reasoning,
                       total=total_input + output)
            _usage_add(family_days.setdefault(family, {}), cutoff_day, timestamp,
                       total_input, cache_read, output, reasoning, total=total_input + output)
            _usage_hour_add(hourly, timestamp, total_input + output)
            _usage_hour_add(family_hourly.setdefault(family, {}), timestamp, total_input + output)
            family_last[family] = max(family_last.get(family) or 0, timestamp)
            entry["last"] = max(entry.get("last") or 0, timestamp)
    entry["offset"] = position
    entry["mtime"] = state.st_mtime
    entry["prefix"] = prefix
    entry["days"] = days
    entry["hourly"] = hourly
    entry["family_days"] = family_days
    entry["family_hourly"] = family_hourly
    entry["family_last"] = family_last
    entry["recent_ids"] = recent
    return entry


def _usage_scan_agy(path, entry, cutoff_day):
    days = entry.setdefault("days", {})
    offset = int(entry.get("offset") or 0)
    state = path.stat()
    if state.st_size == offset and entry.get("mtime") == state.st_mtime:
        entry["mtime"] = state.st_mtime
        return entry
    prefix = _usage_prefix(path)
    rewritten = entry.get("prefix") is not None and prefix is not None and entry["prefix"] != prefix
    reset = state.st_size < offset or rewritten
    if reset:
        days, offset = {}, 0
        entry["last"] = 0
    hourly = {} if reset else _usage_hourly(entry)
    recent = [] if rewritten else (entry.get("recent_steps") if isinstance(entry.get("recent_steps"), list) else [])
    position = offset
    with path.open("rb") as handle:
        handle.seek(offset)
        for raw in handle:
            if not raw.endswith(b"\n"):
                break
            position += len(raw)
            if b'"input_tokens"' not in raw:
                continue
            obj = _usage_json(raw)
            if obj is None:
                continue
            input_tokens = obj.get("input_tokens")
            if isinstance(input_tokens, bool) or not isinstance(input_tokens, (int, float)):
                continue
            step_key = "%s:%s:%s" % (obj.get("step_index"), obj.get("source"), obj.get("type"))
            if step_key in recent:
                continue
            recent = (recent + [step_key])[-USAGE_TAIL_IDS:]
            timestamp = _usage_iso_timestamp(obj.get("created_at")) or state.st_mtime
            cached = int(obj.get("cache_read_tokens") or 0)
            output = int(obj.get("output_tokens") or 0)
            total_input = int(input_tokens) + cached
            _usage_add(days, cutoff_day, timestamp, total_input, cached, output, 0,
                       total=total_input + output)
            _usage_hour_add(hourly, timestamp, total_input + output)
            entry["last"] = max(entry.get("last") or 0, timestamp)
    entry["offset"] = position
    entry["mtime"] = state.st_mtime
    entry["prefix"] = prefix
    entry["days"] = days
    entry["hourly"] = hourly
    entry["recent_steps"] = recent
    return entry


def _usage_trim(days, today):
    for day in list(days):
        if day > today:
            days.pop(day, None)
    return days


def _usage_backfill_name(provider_id, model):
    if provider_id == "_codex_session":
        return "Codex"
    if provider_id in ("codex-1", "codex-2", "codex-api"):
        return {"codex-1": "Codex-1", "codex-2": "Codex-2", "codex-api": "Codex-API"}[provider_id]
    if provider_id == "_agy_session":
        return "Antigravity"
    if provider_id == "_session":
        family = _usage_claude_family(model)
        return {"kimi": "Claude-1 · Kimi", "deepseek": "Claude-2 · DeepSeek"}.get(family, "Claude Code")
    return None


def _usage_backfill():
    """Historical session usage archived by cc-switch before local logs began."""
    database = Path.home() / ".cc-switch/cc-switch.db"
    if not database.is_file():
        return {}
    try:
        connection = sqlite3.connect("file:" + str(database) + "?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return {}
    try:
        rows = connection.execute(
            "SELECT date, provider_id, model, request_count, input_tokens, output_tokens, "
            "cache_read_tokens, cache_creation_tokens FROM usage_daily_rollups"
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        connection.close()
    result = {}
    for date, provider_id, model, requests, input_tokens, output_tokens, cache_read, cache_create in rows:
        name = _usage_backfill_name(provider_id, model)
        day = str(date or "")[:10]
        if not name or not day:
            continue
        bucket = result.setdefault(name, {}).setdefault(day, _usage_empty())
        input_total = int(input_tokens or 0) + int(cache_read or 0) + int(cache_create or 0)
        output = int(output_tokens or 0)
        bucket["input"] += input_total
        bucket["cached"] += int(cache_read or 0)
        bucket["output"] += output
        bucket["total"] += input_total + output
        bucket["requests"] += int(requests or 0)
    return result


def _usage_add_counters(days, day, counters):
    bucket = days.setdefault(day, _usage_empty())
    for key in bucket:
        bucket[key] += int(counters.get(key) or 0)


def _usage_merge(days, source_days):
    for day, bucket in (source_days or {}).items():
        if not isinstance(bucket, dict):
            continue
        target = days.setdefault(day, _usage_empty())
        for key in target:
            target[key] += int(bucket.get(key) or 0)


def scan_usage():
    now = time.time()
    cutoff_day = ""
    today = _usage_day(now)
    cache = read_json(USAGE_CACHE_FILE)
    if cache.get("version") == 4:
        files = cache.get("files") if isinstance(cache.get("files"), dict) else {}
        sessions = cache.get("sessions") if isinstance(cache.get("sessions"), dict) else {}
    else:
        files, sessions = {}, {}
    sources = []
    errors = []
    notes = []
    claimed = set()
    default_codex = (Path.home() / ".codex/sessions")
    try:
        sub_link = Path.home() / ".codex-sub2api/sessions"
        if sub_link.is_symlink() and sub_link.resolve() == default_codex.resolve():
            notes.append("Codex 含 sub2api（共享同一会话日志）")
    except OSError:
        pass
    for spec in _usage_homes():
        days = {}
        hours = [0] * 24
        family_hours = {}
        last = 0
        families = {}
        family_last = {}
        scanners = {"codex": _usage_scan_codex, "claude": _usage_scan_claude, "agy": _usage_scan_agy}
        scanner = scanners[spec["kind"]]
        for path in _usage_files(spec):
            try:
                resolved = path.resolve()
                state = resolved.stat()
            except OSError:
                continue
            inode = (state.st_dev, state.st_ino)
            if inode in claimed:
                continue
            claimed.add(inode)
            key = str(resolved)
            cached_entry = files.get(key) if isinstance(files.get(key), dict) else {}
            entry = copy.deepcopy(cached_entry)
            try:
                if spec["kind"] == "codex":
                    entry = scanner(resolved, entry, cutoff_day, sessions)
                else:
                    entry = scanner(resolved, entry, cutoff_day)
            except (OSError, ValueError, TypeError, KeyError):
                errors.append(spec["name"] + "：有文件读取失败")
                continue
            files[key] = entry
            _usage_merge(days, entry.get("days"))
            for day, bucket in (entry.get("hourly") or {}).items():
                if day == today and isinstance(bucket, list):
                    for index in range(min(24, len(bucket))):
                        hours[index] += int(bucket[index] or 0)
            last = max(last, int(entry.get("last") or 0))
            if spec["kind"] == "claude":
                for family, family_days in (entry.get("family_days") or {}).items():
                    _usage_merge(families.setdefault(family, {}), family_days)
                    family_last[family] = max(family_last.get(family, 0), int((entry.get("family_last") or {}).get(family) or 0))
                for family, hmap in (entry.get("family_hourly") or {}).items():
                    target = family_hours.setdefault(family, [0] * 24)
                    for day, bucket in (hmap or {}).items():
                        if day == today and isinstance(bucket, list):
                            for index in range(min(24, len(bucket))):
                                target[index] += int(bucket[index] or 0)
        if spec["kind"] == "claude" and families:
            names = {"kimi": "Claude-1 · Kimi", "deepseek": "Claude-2 · DeepSeek", "claude": "Claude Code"}
            for family, family_days in sorted(families.items(), key=lambda item: -sum(v["total"] for v in item[1].values())):
                sources.append({
                    "id": spec["id"] + "#" + family,
                    "kind": spec["kind"],
                    "name": names.get(family, "Claude Code · " + family),
                    "home": str(spec["home"]),
                    "last_activity": min(family_last.get(family) or 0, now) or None,
                    "days": _usage_trim(family_days, today),
                    "hours": family_hours.get(family, [0] * 24),
                })
            continue
        sources.append({
            "id": spec["id"],
            "kind": spec["kind"],
            "name": spec["name"],
            "home": str(spec["home"]),
            "last_activity": min(last, now) or None,
            "days": _usage_trim(days, today),
            "hours": hours,
        })
    backfill = _usage_backfill()
    if not backfill and isinstance(cache.get("backfill"), dict):
        backfill = cache["backfill"]
    backfilled = 0
    known = {source["name"] for source in sources}
    for source in sources:
        rows = backfill.get(source["name"])
        if not rows:
            continue
        for day, counters in rows.items():
            if day <= today and day not in source["days"]:
                _usage_add_counters(source["days"], day, counters)
                backfilled += 1
    for name, rows in backfill.items():
        if name in known:
            continue
        kind = "claude" if name.startswith("Claude") else "codex" if name.startswith("Codex") else "agy"
        days = {day: counters for day, counters in rows.items() if day <= today}
        if days:
            sources.append({"id": "backfill:" + name, "kind": kind, "name": name,
                            "home": "cc-switch", "last_activity": None, "days": days,
                            "hours": [0] * 24})
            backfilled += len(days)
    if backfilled:
        notes.append("本地日志未覆盖的历史由 cc-switch 归档补齐")
    write_json(USAGE_CACHE_FILE, {"version": 4, "generated_at": now, "files": files,
                                  "sessions": sessions, "backfill": backfill})
    result = {
        "version": VERSION,
        "generated_at": now,
        "window_days": None,
        "sources": sources,
        "errors": errors,
        "notes": notes,
    }
    write_json(USAGE_SNAPSHOT_FILE, result)
    return result


def main():
    if "--usage-cached" in sys.argv:
        snapshot = read_json(USAGE_SNAPSHOT_FILE)
        if not snapshot.get("sources"):
            snapshot = {"version": VERSION, "generated_at": 0, "window_days": None,
                        "sources": [], "errors": [], "notes": []}
        print(json.dumps(snapshot, ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    if "--usage-json" in sys.argv:
        print(json.dumps(scan_usage(), ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    if "--set-openai-admin-key" in sys.argv:
        try:
            configure_openai_admin_key()
        except QuotaError as exc:
            print("Admin Key 无效或无权读取组织费用" if str(exc) in ("auth_error", "access_denied")
                  else ERRORS.get(str(exc), "费用查询配置失败"))
            return 1
        print("OpenAI费用查询已配置。")
        return 0
    if "--background-refresh" in sys.argv:
        return background_refresh()
    reason = os.environ.get("SWIFTBAR_PLUGIN_REFRESH_REASON", "")
    manual = "--refresh" in sys.argv or reason in MANUAL_REFRESH_REASONS
    passive = reason in PASSIVE_REFRESH_REASONS
    render_only = passive or (manual and "--refresh" not in sys.argv)
    spawned = False
    if manual and not passive and "--refresh" not in sys.argv:
        spawned = spawn_background_refresh()
    rows = collect(manual=manual and not render_only, render_only=render_only, refreshing=spawned)
    if "--json" in sys.argv:
        print(json.dumps({"version": VERSION, "sources": rows}, ensure_ascii=False, allow_nan=False, indent=2))
    else:
        render(rows)


def render_error():
    colors = palette()
    print("AI 额度\n---\n额度读取失败 · 请检查配置 | color=" + colors["warning"])
    print("刷新 | refresh=true color=" + colors["primary"])


if __name__ == "__main__":
    try:
        sys.exit(main() or 0)
    except Exception:
        # Endpoint exceptions can contain credential-bearing URLs; never echo them.
        render_error()
        sys.exit(1)
