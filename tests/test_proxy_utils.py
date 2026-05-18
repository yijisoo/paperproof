"""Tests for src/proxy_utils.py — config loading and URL construction."""
import json
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import proxy_utils


# ── Helpers ───────────────────────────────────────────────────────────────────

def _write_config(tmp_path, data):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data))
    return str(p)


QUERY_PARAM_CONFIG = {
    "proxy_prefix": "https://ezproxy.uwaterloo.ca/login?url=",
    "proxy_style": "query_param",
}

PATH_PREFIX_CONFIG = {
    "proxy_prefix": "https://libra.kaist.ac.kr",
    "proxy_style": "path_prefix",
}


# ── load_config: error paths ──────────────────────────────────────────────────

def test_load_config_missing_file(tmp_path):
    with pytest.raises(SystemExit):
        proxy_utils.load_config(str(tmp_path / "nonexistent.json"))


def test_load_config_malformed_json(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{bad json}")
    with pytest.raises(SystemExit):
        proxy_utils.load_config(str(p))


def test_load_config_invalid_proxy_style(tmp_path):
    path = _write_config(tmp_path, {
        "proxy_prefix": "https://example.com/login?url=",
        "proxy_style": "path_prefx",  # typo
    })
    with pytest.raises(SystemExit):
        proxy_utils.load_config(path)


def test_load_config_missing_proxy_prefix(tmp_path):
    path = _write_config(tmp_path, {"proxy_style": "query_param"})
    with pytest.raises(SystemExit):
        proxy_utils.load_config(path)


# ── load_config: happy paths ──────────────────────────────────────────────────

def test_load_config_query_param(tmp_path):
    path = _write_config(tmp_path, QUERY_PARAM_CONFIG)
    cfg = proxy_utils.load_config(path)
    assert cfg["proxy_style"] == "query_param"
    assert cfg["proxy_prefix"] == "https://ezproxy.uwaterloo.ca/login?url="
    assert cfg["proxy_encode_target"] is True  # default for query_param


def test_load_config_path_prefix(tmp_path):
    path = _write_config(tmp_path, PATH_PREFIX_CONFIG)
    cfg = proxy_utils.load_config(path)
    assert cfg["proxy_style"] == "path_prefix"
    assert cfg["proxy_encode_target"] is False  # default for path_prefix


def test_load_config_strips_trailing_slash(tmp_path):
    path = _write_config(tmp_path, {
        "proxy_prefix": "https://libra.kaist.ac.kr/",  # trailing slash
        "proxy_style": "path_prefix",
    })
    cfg = proxy_utils.load_config(path)
    assert not cfg["proxy_prefix"].endswith("/")


def test_load_config_proxy_encode_target_override(tmp_path):
    path = _write_config(tmp_path, {**QUERY_PARAM_CONFIG, "proxy_encode_target": False})
    cfg = proxy_utils.load_config(path)
    assert cfg["proxy_encode_target"] is False


def test_load_config_oa_extra_domains(tmp_path):
    path = _write_config(tmp_path, {**QUERY_PARAM_CONFIG, "oa_extra_domains": ["nature.com"]})
    cfg = proxy_utils.load_config(path)
    assert "nature.com" in cfg["oa_extra_domains"]


def test_load_config_proxy_test_url(tmp_path):
    path = _write_config(tmp_path, {**QUERY_PARAM_CONFIG, "proxy_test_url": "https://doi.org/10.xxxx/test"})
    cfg = proxy_utils.load_config(path)
    assert cfg["proxy_test_url"] == "https://doi.org/10.xxxx/test"


# ── needs_proxy ───────────────────────────────────────────────────────────────

def _cfg(tmp_path, data=None):
    path = _write_config(tmp_path, data or QUERY_PARAM_CONFIG)
    return proxy_utils.load_config(path)


def test_needs_proxy_arxiv(tmp_path):
    assert not proxy_utils.needs_proxy("https://arxiv.org/abs/2301.00001", _cfg(tmp_path))


def test_needs_proxy_neurips(tmp_path):
    assert not proxy_utils.needs_proxy("https://proceedings.neurips.cc/paper/2020", _cfg(tmp_path))


def test_needs_proxy_paywalled(tmp_path):
    assert proxy_utils.needs_proxy("https://doi.org/10.1037/0033-2909.133.1.65", _cfg(tmp_path))


def test_needs_proxy_oa_extra_domain(tmp_path):
    path = _write_config(tmp_path, {**QUERY_PARAM_CONFIG, "oa_extra_domains": ["nature.com"]})
    cfg = proxy_utils.load_config(path)
    assert not proxy_utils.needs_proxy("https://www.nature.com/articles/s41586-021-00003-z", cfg)


# ── build_proxy_url ───────────────────────────────────────────────────────────

def test_build_proxy_url_query_param_clean(tmp_path):
    cfg = _cfg(tmp_path)
    url, used = proxy_utils.build_proxy_url("https://doi.org/10.1145/12345", cfg)
    assert url == "https://ezproxy.uwaterloo.ca/login?url=https%3A%2F%2Fdoi.org%2F10.1145%2F12345"
    assert used is True


def test_build_proxy_url_query_param_with_query_string(tmp_path):
    cfg = _cfg(tmp_path)
    target = "https://tandfonline.com/doi/10.xxxx?needAccess=true"
    url, used = proxy_utils.build_proxy_url(target, cfg)
    # The "?" in the target must be encoded so EZproxy parses it correctly
    assert "?" not in url.split("login?url=", 1)[1]
    assert used is True


def test_build_proxy_url_query_param_no_encoding(tmp_path):
    path = _write_config(tmp_path, {**QUERY_PARAM_CONFIG, "proxy_encode_target": False})
    cfg = proxy_utils.load_config(path)
    url, used = proxy_utils.build_proxy_url("https://doi.org/10.1145/12345", cfg)
    assert url == "https://ezproxy.uwaterloo.ca/login?url=https://doi.org/10.1145/12345"
    assert used is True


def test_build_proxy_url_path_prefix(tmp_path):
    path = _write_config(tmp_path, PATH_PREFIX_CONFIG)
    cfg = proxy_utils.load_config(path)
    url, used = proxy_utils.build_proxy_url("https://doi.org/10.1145/12345", cfg)
    assert url == "https://libra.kaist.ac.kr/_Lib_Proxy_Url/https://doi.org/10.1145/12345"
    assert used is True


def test_build_proxy_url_path_prefix_no_double_slash(tmp_path):
    path = _write_config(tmp_path, {**PATH_PREFIX_CONFIG, "proxy_prefix": "https://libra.kaist.ac.kr/"})
    cfg = proxy_utils.load_config(path)
    url, _ = proxy_utils.build_proxy_url("https://doi.org/10.1145/12345", cfg)
    assert "//_Lib_Proxy_Url/" not in url


def test_build_proxy_url_arxiv_rewrite(tmp_path):
    cfg = _cfg(tmp_path)
    url, used = proxy_utils.build_proxy_url("https://arxiv.org/abs/2301.00001", cfg)
    assert url == "https://arxiv.org/pdf/2301.00001"
    assert used is False


def test_build_proxy_url_oa_domain(tmp_path):
    cfg = _cfg(tmp_path)
    url, used = proxy_utils.build_proxy_url("https://openreview.net/pdf?id=abc123", cfg)
    assert url == "https://openreview.net/pdf?id=abc123"
    assert used is False
