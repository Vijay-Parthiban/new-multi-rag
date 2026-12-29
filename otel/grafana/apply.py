#!/usr/bin/env python3
"""Create the RAG Platform Grafana folder, dashboards and alert rules.

Idempotent: dashboards are upserted with overwrite, alert rules by UID. Uses only the
Grafana HTTP API, so it works against Grafana Cloud and self-hosted Grafana alike.

Environment (or flags):
  GRAFANA_URL             stack URL, e.g. https://yourstack.grafana.net
  GRAFANA_API_TOKEN       service-account token, or a full auth header when it starts
                          with "Bearer " / "Basic "
  GRAFANA_FOLDER_UID      folder UID (default: rag-platform)
  GRAFANA_PROM_DS_UID     Prometheus datasource UID (default: first prometheus)
  GRAFANA_LOKI_DS_UID     Loki datasource UID (default: first loki; logs panels are
                          dropped when missing)
  GRAFANA_TEMPO_DS_UID    Tempo datasource UID (for the Traces dashboard; not required)
  GRAFANA_ALERT_WEBHOOK_URL   optional webhook contact point
  GRAFANA_ALERT_WEBHOOK_NAME  optional contact-point name

Examples:
  python otel/grafana/apply.py --dry-run
  GRAFANA_URL=https://my.grafana.net GRAFANA_API_TOKEN=... python otel/grafana/apply.py --only dashboards
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DASHBOARDS = ROOT / "dashboards"
RULES = ROOT / "alerts" / "rules.json"

PROM = "${DS_PROMETHEUS}"
LOKI = "${DS_LOKI}"
TEMPO = "${DS_TEMPO}"


class GrafanaError(RuntimeError):
    """An API call returned a non-2xx response."""

    def __init__(self, method: str, path: str, status: int, body: str) -> None:
        self.status = status
        self.body = body
        super().__init__(f"{method} {path} -> {status}: {body[:400]}")


class Client:
    def __init__(self, base: str, token: str, timeout: float = 30.0) -> None:
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout

    def call(
        self,
        method: str,
        path: str,
        payload: Any | None = None,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = (
                self.token if self.token.startswith(("Bearer ", "Basic ")) else f"Bearer {self.token}"
            )
        if extra_headers:
            headers.update(extra_headers)
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                if not raw:
                    return None
                try:
                    return json.loads(raw)
                except ValueError:
                    return raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise GrafanaError(method, path, exc.code, body) from exc


def substitute(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: substitute(item, mapping) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute(item, mapping) for item in value]
    if isinstance(value, str):
        for placeholder, uid in mapping.items():
            value = value.replace(placeholder, uid)
        return value
    return value


def prune_unresolved(panels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop panels that still point at a datasource this stack does not have."""
    keep: list[dict[str, Any]] = []
    for panel in panels:
        panel_uid = str((panel.get("datasource") or {}).get("uid", ""))
        target_uids = [
            str((target.get("datasource") or {}).get("uid", ""))
            for target in panel.get("targets", [])
        ]
        if panel_uid.startswith("${DS_") or any(uid.startswith("${DS_") for uid in target_uids):
            print(f"  skip panel {panel.get('id')} ({panel.get('title')!r}): datasource missing")
            continue
        keep.append(panel)
    return keep


# Grafana Cloud ships helper datasources next to the real ones: `grafanacloud-usage`
# (prometheus) and `grafanacloud-alert-state-history` (loki) appear before the stack's
# `grafanacloud-prom` and `grafanacloud-logs`, so "first of type" picks the wrong one.
# Prefer the default datasource, then the standard stack UID, then anything that is not
# an internal usage/alert-history feed.
_INTERNAL_UID_HINTS = ("usage", "alert-state-history", "usage-insights")
_STANDARD_UIDS = ("grafanacloud-prom", "grafanacloud-logs", "grafanacloud-traces")


def _pick_datasource(items: list[dict[str, Any]], ds_type: str) -> str:
    candidates = [
        item for item in items if str(item.get("type", "")).lower() == ds_type
    ]
    if not candidates:
        return ""

    def rank(item: dict[str, Any]) -> tuple[int, int, int]:
        uid = str(item.get("uid", ""))
        is_default = 0 if item.get("isDefault") else 1
        standard = 0 if uid in _STANDARD_UIDS else 1
        internal = 1 if any(hint in uid for hint in _INTERNAL_UID_HINTS) else 0
        return (is_default, standard, internal)

    return str(sorted(candidates, key=rank)[0].get("uid", ""))


def resolve_datasources(client: Client | None) -> dict[str, str]:
    """Map placeholders to real UIDs, honouring the environment first."""
    overrides = {
        PROM: os.getenv("GRAFANA_PROM_DS_UID", "").strip(),
        LOKI: os.getenv("GRAFANA_LOKI_DS_UID", "").strip(),
        TEMPO: os.getenv("GRAFANA_TEMPO_DS_UID", "").strip(),
    }
    if client is None:
        unresolved = [key for key, uid in overrides.items() if not uid]
        if unresolved:
            print(f"dry run: unresolved datasources {unresolved}")
        return {key: uid for key, uid in overrides.items() if uid}

    items = client.call("GET", "/api/datasources") or []
    discovered = {
        PROM: _pick_datasource(items, "prometheus"),
        LOKI: _pick_datasource(items, "loki"),
        TEMPO: _pick_datasource(items, "tempo"),
    }
    mapping = {key: overrides[key] or discovered[key] for key in overrides}
    if not mapping[PROM]:
        raise SystemExit(
            "No Prometheus datasource found. Set GRAFANA_PROM_DS_UID, or add a "
            "Prometheus (Grafana Cloud Metrics) datasource to the stack."
        )
    return {key: uid for key, uid in mapping.items() if uid}


def ensure_folder(client: Client, uid: str, title: str) -> None:
    try:
        client.call("GET", f"/api/folders/{uid}")
        return
    except GrafanaError as exc:
        if exc.status != 404:
            raise
    try:
        client.call("POST", "/api/folders", {"uid": uid, "title": title})
    except GrafanaError as exc:
        if exc.status not in (409, 412):
            raise


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path}: invalid JSON: {exc}") from exc


def apply_dashboards(client: Client | None, folder_uid: str, mapping: dict[str, str]) -> None:
    for path in sorted(DASHBOARDS.glob("*.json")):
        dashboard = load_json(path)
        title = dashboard.get("title", path.stem)
        if client is None:
            print(f"dry run: dashboard {dashboard.get('uid')} {title!r} ({len(dashboard.get('panels', []))} panels)")
            continue
        dashboard = substitute(dashboard, mapping)
        dashboard.pop("__inputs", None)
        dashboard.pop("id", None)
        dashboard["panels"] = prune_unresolved(dashboard.get("panels", []))
        client.call(
            "POST",
            "/api/dashboards/db",
            {
                "dashboard": dashboard,
                "folderUid": folder_uid,
                "overwrite": True,
                "message": "provisioned by otel/grafana/apply.py",
            },
        )
        print(f"dashboard upserted: {dashboard.get('uid')} {title!r}")


def rule_payload(
    spec: dict[str, Any], folder_uid: str, org_id: int, prom_uid: str
) -> dict[str, Any]:
    window = 1800
    return {
        "uid": spec["uid"],
        "title": spec["title"],
        "orgID": org_id,
        "folderUID": folder_uid,
        "ruleGroup": "rag-platform",
        "condition": "C",
        "noDataState": spec.get("no_data_state", "OK"),
        "execErrState": "Error",
        "for": spec.get("for", "10m"),
        "isPaused": False,
        "labels": {"severity": spec.get("severity", "warning"), "team": "rag-platform"},
        "annotations": {
            "summary": spec.get("summary", spec["title"]),
            "description": spec.get("description", ""),
        },
        "data": [
            {
                "refId": "A",
                "relativeTimeRange": {"from": window, "to": 0},
                "datasourceUid": prom_uid,
                "model": {
                    "editorMode": "code",
                    "expr": spec["expr"],
                    "instant": True,
                    "range": False,
                    "intervalMs": 60000,
                    "maxDataPoints": 43200,
                    "legendFormat": "__auto",
                },
            },
            {
                "refId": "C",
                "relativeTimeRange": {"from": window, "to": 0},
                "datasourceUid": "__expr__",
                "model": {
                    "conditions": [
                        {
                            "evaluator": {
                                "params": [spec["threshold"]],
                                "type": spec.get("evaluator", "gt"),
                            },
                            "operator": {"type": "and"},
                            "query": {"params": ["A"]},
                            "reducer": {"params": [], "type": "last"},
                            "type": "query",
                        }
                    ],
                    "datasource": {"type": "__expr__", "uid": "__expr__"},
                    "expression": "A",
                    "intervalMs": 60000,
                    "maxDataPoints": 43200,
                    "refId": "C",
                    "type": "threshold",
                },
            },
        ],
    }


def apply_rules(client: Client | None, folder_uid: str, prom_uid: str) -> None:
    document = load_json(RULES)
    specs = document.get("rules", [])
    if client is None:
        for spec in specs:
            print(
                f"dry run: rule {spec['uid']} {spec['title']!r} "
                f"({spec['expr']} > {spec['threshold']} for {spec.get('for')}, {spec.get('severity')})"
            )
        return
    org = client.call("GET", "/api/org") or {}
    org_id = int(org.get("id", 1))
    headers = {"X-Disable-Provenance": "true"}
    for spec in specs:
        payload = rule_payload(spec, folder_uid, org_id, prom_uid)
        try:
            client.call(
                "PUT",
                f"/api/v1/provisioning/alert-rules/{spec['uid']}",
                payload,
                extra_headers=headers,
            )
            action = "updated"
        except GrafanaError as exc:
            if exc.status != 404:
                raise
            client.call(
                "POST", "/api/v1/provisioning/alert-rules", payload, extra_headers=headers
            )
            action = "created"
        print(f"alert rule {action}: {spec['uid']} {spec['title']!r}")


def apply_contact_point(client: Client | None) -> None:
    url = os.getenv("GRAFANA_ALERT_WEBHOOK_URL", "").strip()
    if not url:
        return
    name = os.getenv("GRAFANA_ALERT_WEBHOOK_NAME", "rag-platform-webhook").strip()
    uid = "rag-platform-webhook"
    payload = {
        "uid": uid,
        "name": name,
        "type": "webhook",
        "settings": {"url": url},
        "disableResolveMessage": False,
    }
    if client is None:
        print(f"dry run: contact point {uid} ({name})")
        return
    headers = {"X-Disable-Provenance": "true"}
    try:
        client.call(
            "PUT", f"/api/v1/provisioning/contact-points/{uid}", payload, extra_headers=headers
        )
        action = "updated"
    except GrafanaError as exc:
        if exc.status != 404:
            raise
        client.call("POST", "/api/v1/provisioning/contact-points", payload, extra_headers=headers)
        action = "created"
    print(f"contact point {action}: {name}")
    print("  note: alert routing stays on the default notification policy; attach this "
          "contact point there (or by label) in Alerting → Notification policies.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.getenv("GRAFANA_URL", ""))
    parser.add_argument("--token", default=os.getenv("GRAFANA_API_TOKEN", ""))
    parser.add_argument("--folder", default=os.getenv("GRAFANA_FOLDER_UID", "rag-platform"))
    parser.add_argument("--only", choices=("dashboards", "alerts", "all"), default="all")
    parser.add_argument("--dry-run", action="store_true", help="validate files, make no calls")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args(argv)

    client: Client | None = None
    if not args.dry_run:
        if not args.url or not args.token:
            print(
                "GRAFANA_URL and GRAFANA_API_TOKEN are required (or pass --url/--token).\n"
                "Create a service-account token with dashboards:write, folders:write, "
                "alert.rules:write and datasources:read.",
                file=sys.stderr,
            )
            return 2
        client = Client(args.url, args.token, args.timeout)

    try:
        mapping = resolve_datasources(client)
        if client is not None:
            ensure_folder(client, args.folder, "RAG Platform")

        if args.only in ("dashboards", "all"):
            apply_dashboards(client, args.folder, mapping)
        if args.only in ("alerts", "all"):
            apply_rules(client, args.folder, mapping.get(PROM, "PROM_UID"))
            apply_contact_point(client)
    except GrafanaError as exc:
        print(f"Grafana API error: {exc}", file=sys.stderr)
        if exc.status in (401, 403):
            print(
                "The token was rejected or lacks a scope. Use a service-account token "
                "with dashboards:write, folders:write, alert.rules:write and "
                "datasources:read; a glc_ Cloud API key does not authenticate to the "
                "stack API.",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
