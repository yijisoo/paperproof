#!/usr/bin/env python3
"""
Config loader and proxy URL builder for the /fetch-pdfs skill.

Called at runtime by SKILL.md Step 0 via dynamic path detection.
Imported by tests/test_proxy_utils.py for unit testing.

When run as __main__: validates config and exits 0 on success.
"""
import json
import os
import sys
from urllib.parse import quote

CONFIG_PATH = os.path.expanduser("~/.research-tools/config.json")
VALID_PROXY_STYLES = {"query_param", "path_prefix"}

OA_DOMAINS = [
    "arxiv.org",
    "openreview.net",
    "proceedings.mlr.press",
    "proceedings.neurips.cc",
    "plos.org",
    "frontiersin.org",
    "pubmedcentral.nih.gov",
    "ncbi.nlm.nih.gov/pmc",
    "biorxiv.org",
    "medrxiv.org",
]


def load_config(config_path=None):
    """Load and validate ~/.research-tools/config.json.

    Required fields: proxy_prefix, proxy_style
    Optional fields: oa_extra_domains, login_url, zotero_db_path,
                     zotero_user_id, proxy_encode_target, proxy_test_url

    Raises SystemExit on missing file, malformed JSON, or invalid proxy_style.
    """
    path = config_path or CONFIG_PATH

    if not os.path.exists(path):
        print(
            f"ERROR: Config file not found: {path}\n"
            "Create ~/.research-tools/config.json before running /fetch-pdfs.\n"
            "See SETUP.md for a complete example and required fields."
        )
        sys.exit(1)

    try:
        with open(path) as f:
            cfg = json.load(f)
    except json.JSONDecodeError as e:
        print(f"ERROR: Malformed JSON in {path}: {e}")
        sys.exit(1)

    proxy_style = cfg.get("proxy_style", "")
    if proxy_style not in VALID_PROXY_STYLES:
        print(
            f"ERROR: Invalid proxy_style {proxy_style!r} in {path}.\n"
            f"Valid values: {sorted(VALID_PROXY_STYLES)}"
        )
        sys.exit(1)

    proxy_prefix = cfg.get("proxy_prefix", "").rstrip("/")
    if not proxy_prefix:
        print(f"ERROR: proxy_prefix is required in {path}")
        sys.exit(1)

    # Defaults for optional fields
    oa_extra = cfg.get("oa_extra_domains", [])
    login_url = cfg.get("login_url") or proxy_prefix
    zotero_db_path = cfg.get("zotero_db_path") or _detect_zotero_db()
    zotero_user_id = cfg.get("zotero_user_id")

    # proxy_encode_target: default True for query_param, False for path_prefix
    if "proxy_encode_target" in cfg:
        proxy_encode_target = bool(cfg["proxy_encode_target"])
    else:
        proxy_encode_target = (proxy_style == "query_param")

    proxy_test_url = cfg.get("proxy_test_url")

    return {
        "proxy_prefix": proxy_prefix,
        "proxy_style": proxy_style,
        "oa_extra_domains": oa_extra,
        "login_url": login_url,
        "zotero_db_path": zotero_db_path,
        "zotero_user_id": zotero_user_id,
        "proxy_encode_target": proxy_encode_target,
        "proxy_test_url": proxy_test_url,
    }


def _detect_zotero_db():
    """Auto-detect the Zotero SQLite path for macOS and Linux."""
    candidates = [
        os.path.expanduser("~/Zotero/zotero.sqlite"),
    ]
    # Linux snap install
    import glob
    candidates += glob.glob(os.path.expanduser("~/snap/zotero/*/Zotero/zotero.sqlite"))

    for path in candidates:
        if os.path.exists(path):
            return path
    return os.path.expanduser("~/Zotero/zotero.sqlite")  # best guess, may not exist yet


def get_oa_domains(config):
    """Return the full OA domain list (built-in + user extras)."""
    return OA_DOMAINS + config.get("oa_extra_domains", [])


def needs_proxy(target_url, config):
    """Return True if this URL requires the institutional proxy."""
    return not any(d in target_url for d in get_oa_domains(config))


def build_proxy_url(target_url, config):
    """Construct the proxied URL for a target.

    query_param style:  prefix + encoded_target
    path_prefix style:  prefix + /_Lib_Proxy_Url/ + target (no encoding)

    Returns (proxied_url, proxy_was_used).
    For OA URLs, returns (original_url_or_pdf_rewrite, False).
    """
    if not needs_proxy(target_url, config):
        # arXiv: rewrite abs → pdf for direct download
        if "arxiv.org/abs/" in target_url:
            arxiv_id = target_url.split("/abs/")[-1]
            return f"https://arxiv.org/pdf/{arxiv_id}", False
        return target_url, False

    prefix = config["proxy_prefix"]
    style = config["proxy_style"]

    if style == "query_param":
        if config.get("proxy_encode_target", True):
            return prefix + quote(target_url, safe=""), True
        return prefix + target_url, True

    if style == "path_prefix":
        # prefix is bare hostname (e.g. https://libra.kaist.ac.kr)
        return f"{prefix}/_Lib_Proxy_Url/{target_url}", True

    raise ValueError(f"Unknown proxy_style: {style!r}")


if __name__ == "__main__":
    cfg = load_config()
    print(f"Config OK: proxy_style={cfg['proxy_style']}, prefix={cfg['proxy_prefix']}")
    print(f"  zotero_db: {cfg['zotero_db_path']}")
    print(f"  proxy_encode_target: {cfg['proxy_encode_target']}")
    if cfg["proxy_test_url"]:
        print(f"  proxy_test_url: {cfg['proxy_test_url']}")
    print(f"  oa_extra_domains: {cfg['oa_extra_domains']}")
