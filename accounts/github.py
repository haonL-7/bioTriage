"""GitHub OAuth 客户端（authorization code，scope=read:user）。

与 orcid.py 的差异：GitHub 没有 OIDC userinfo，用 REST /user 取 id + login；
身份键在 users.orcid_id 里以 "github:<id>" 存放，其余表（stars / evaluations /
auth_tokens）沿用 user_orcid 外键，不需要迁移。
"""
import json
import os
from urllib.parse import urlencode

import requests

AUTHORIZE_ENDPOINT = "https://github.com/login/oauth/authorize"
TOKEN_ENDPOINT = "https://github.com/login/oauth/access_token"
USER_ENDPOINT = "https://api.github.com/user"
TIMEOUT = 15
IDENTITY_PREFIX = "github:"


class GithubError(Exception):
    """GitHub 交互失败（配置缺失或远端错误）。"""


def client_id() -> str:
    return (os.getenv("GITHUB_CLIENT_ID") or "").strip()


def client_secret() -> str:
    return (os.getenv("GITHUB_CLIENT_SECRET") or "").strip()


def configured() -> bool:
    return bool(client_id() and client_secret())


def _normalise(data: dict) -> dict:
    login = str(data.get("login") or "").strip()
    gid = data.get("id")
    if not login or gid is None:
        raise GithubError("GitHub 用户信息缺少 id/login")
    return {
        "github_id": str(gid),
        "login": login,
        "name": str(data.get("name") or "").strip() or login,
        "identity": IDENTITY_PREFIX + str(gid),
    }


def fake_profile() -> dict | None:
    """测试钩子：BT_TESTING=1 且 BT_FAKE_GITHUB 给出 profile 时不发起网络请求。"""
    if os.getenv("BT_TESTING") != "1":
        return None
    raw = os.getenv("BT_FAKE_GITHUB")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GithubError(f"BT_FAKE_GITHUB 不是合法 JSON：{exc}") from exc
    return _normalise(data)


def build_authorize_url(state: str, redirect_uri: str) -> str:
    if not configured():
        raise GithubError("GitHub 登录未配置：请设置 GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET")
    params = {
        "client_id": client_id(),
        "redirect_uri": redirect_uri,
        "scope": "read:user",
        "state": state,
        "allow_signup": "true",
    }
    return f"{AUTHORIZE_ENDPOINT}?{urlencode(params)}"


def exchange_code(code: str, redirect_uri: str) -> str:
    """用授权码换 access_token。"""
    if not configured():
        raise GithubError("GitHub 登录未配置：请设置 GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET")
    try:
        response = requests.post(
            TOKEN_ENDPOINT,
            data={
                "client_id": client_id(),
                "client_secret": client_secret(),
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={"Accept": "application/json"},
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise GithubError(f"token 端点请求失败：{exc}") from exc
    if response.status_code != 200:
        raise GithubError(f"token 端点返回 HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise GithubError("token 端点返回的不是合法 JSON") from exc
    access_token = data.get("access_token") if isinstance(data, dict) else None
    if not access_token:
        raise GithubError("token 响应缺少 access_token")
    return access_token


def fetch_profile(access_token: str) -> dict:
    try:
        response = requests.get(
            USER_ENDPOINT,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "bioTriage-Open",
            },
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise GithubError(f"user 端点请求失败：{exc}") from exc
    if response.status_code != 200:
        raise GithubError(f"user 端点返回 HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise GithubError("user 端点返回的不是合法 JSON") from exc
    return _normalise(data)
