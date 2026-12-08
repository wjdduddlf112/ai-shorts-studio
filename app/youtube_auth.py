"""Google desktop OAuth with loopback PKCE and local per-user credentials."""

import base64
import ctypes
import hashlib
import json
import os
import secrets
import time
import webbrowser
from dataclasses import dataclass
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener

from app.cancel import check
from app.local_llm import NoRedirect

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
SCOPES = ("https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly")
GOOGLE_HOSTS = {"oauth2.googleapis.com", "www.googleapis.com", "youtube.googleapis.com"}


class YouTubeError(RuntimeError):
    pass


class NetworkError(YouTubeError):
    pass


@dataclass(frozen=True)
class Reply:
    status: int
    headers: dict
    data: dict


def google_url(value: str, hosts=GOOGLE_HOSTS) -> bool:
    url = urlsplit(value)
    return (url.scheme == "https" and url.hostname in hosts and not url.username and not url.password
            and url.port in (443, None) and not url.fragment)


class GoogleTransport:
    def __init__(self):
        self.opener = build_opener(NoRedirect())

    def request(self, method: str, url: str, headers: dict | None = None, data: bytes | None = None) -> Reply:
        if not google_url(url):
            raise YouTubeError("Google API 응답에 올바르지 않은 주소가 포함되어 있습니다.")
        request = Request(url, method=method, headers=headers or {}, data=data)
        try:
            try:
                response = self.opener.open(request, timeout=45)
            except HTTPError as exc:
                response = exc
            with response:
                raw = response.read(1024 * 1024)
                try:
                    body = json.loads(raw) if raw else {}
                except (ValueError, UnicodeError):
                    body = {}
                return Reply(response.code, {key.lower(): value for key, value in response.headers.items()},
                             body if isinstance(body, dict) else {})
        except (URLError, OSError, HTTPException):
            raise NetworkError("Google에 연결하지 못했습니다. 연결을 확인하고 다시 시도하세요.") from None


def user_directory() -> Path:
    base = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) if os.name == "nt"
            else Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")))
    return base / "AI Shorts Studio" / "YouTube"


def dpapi(data: bytes, protect: bool) -> bytes:
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("ptr", ctypes.POINTER(ctypes.c_ubyte))]

    raw = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    incoming, outgoing = Blob(len(data), raw), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    call = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    call.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    call.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not call(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(outgoing.ptr, outgoing.size)
    finally:
        kernel.LocalFree(outgoing.ptr)


class Vault:
    def __init__(self, root: Path | None = None):
        self.root = root or user_directory()

    def read(self, name: str) -> dict:
        path = self.root / (name + ".dat")
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return {}
        data = dpapi(raw, protect=False) if os.name == "nt" else raw
        return json.loads(data)

    def write(self, name: str, value: dict) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            self.root.chmod(0o700)
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        if os.name == "nt":
            data = dpapi(data, protect=True)
        with NamedTemporaryFile(dir=self.root, delete=False) as pending:
            temp = Path(pending.name)
            try:
                pending.write(data)
                pending.flush()
                os.fsync(pending.fileno())
            except BaseException:
                pending.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            os.replace(temp, self.root / (name + ".dat"))
        finally:
            temp.unlink(missing_ok=True)

    def forget(self, name: str) -> None:
        (self.root / (name + ".dat")).unlink(missing_ok=True)


def read_client(path: Path) -> dict:
    try:
        installed = json.loads(path.read_text(encoding="utf-8-sig"))["installed"]
        client_id, client_secret = installed["client_id"], installed["client_secret"]
        if isinstance(client_id, str) and client_id.endswith(".apps.googleusercontent.com") and client_secret:
            return {"client_id": client_id, "client_secret": str(client_secret)}
    except (OSError, ValueError, TypeError, KeyError):
        pass
    raise YouTubeError("Google Cloud에서 만든 데스크톱 OAuth 클라이언트 JSON 파일을 선택하세요.")


def authorize(client: dict, open_browser=None, timeout: int = 180) -> tuple[str, dict]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(32)
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def do_GET(self):
            address = urlsplit(self.path)
            query = parse_qs(address.query)
            returned = query.get("state", [""])[0]
            valid = address.path == "/oauth/callback" and secrets.compare_digest(returned.encode(), state.encode())
            if valid:
                result["code"] = query.get("code", [""])[0]
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(("AI Shorts Studio로 돌아가세요." if valid else "올바르지 않은 OAuth 응답입니다.").encode())

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = 0.5
        redirect = f"http://127.0.0.1:{server.server_port}/oauth/callback"
        url = AUTH + "?" + urlencode({"client_id": client["client_id"], "redirect_uri": redirect,
                                     "response_type": "code", "scope": " ".join(SCOPES), "state": state,
                                     "code_challenge": challenge, "code_challenge_method": "S256",
                                     "access_type": "offline", "prompt": "consent select_account"})
        if not (open_browser or webbrowser.open)(url):
            raise YouTubeError("기본 웹 브라우저를 열 수 없습니다.")
        limit = time.monotonic() + timeout
        while not result and time.monotonic() < limit:
            check()
            server.handle_request()
    if not result.get("code"):
        raise YouTubeError("Google 로그인이 취소되었거나 시간이 초과되었습니다.")
    return result["code"], {"redirect_uri": redirect, "code_verifier": verifier}


def error_text(reply: Reply) -> str:
    error = reply.data.get("error", {})
    reasons = error.get("errors", []) if isinstance(error, dict) else []
    reason = reasons[0].get("reason", "") if reasons and isinstance(reasons[0], dict) else ""
    known = {"quotaExceeded": "YouTube API 할당량을 초과했습니다.", "uploadLimitExceeded": "채널의 업로드 한도에 도달했습니다.",
             "insufficientPermissions": "채널 연결 권한을 확인하고 다시 연결하세요.",
             "youtubeSignupRequired": "이 계정에 YouTube 채널이 필요합니다.",
             "invalidPublishAt": "예약 시각을 확인하세요."}
    return known.get(reason, f"YouTube가 요청을 거부했습니다 (HTTP {reply.status}).")


class GoogleAccount:
    def __init__(self, vault: Vault, transport: GoogleTransport):
        self.vault = vault
        self.transport = transport

    def token(self, form: dict) -> dict:
        response = self.transport.request("POST", TOKEN, {"Content-Type": "application/x-www-form-urlencoded"},
                                          urlencode(form).encode())
        if response.status != 200 or not response.data.get("access_token"):
            raise YouTubeError("Google 인증에 실패했습니다. OAuth 설정을 확인하거나 채널을 다시 연결하세요.")
        return response.data

    def channel(self, token: str) -> dict:
        reply = self.transport.request("GET", API + "/channels?part=snippet&mine=true", bearer(token))
        if reply.status != 200:
            raise YouTubeError(error_text(reply))
        items = reply.data.get("items", [])
        if len(items) != 1 or not items[0].get("id"):
            raise YouTubeError("연결할 YouTube 채널을 Google 로그인 화면에서 선택하세요.")
        return {"id": items[0]["id"], "title": items[0]["snippet"]["title"]}

    def connect(self, path: Path) -> dict:
        client = read_client(path)
        code, proof = authorize(client)
        tokens = self.token(client | proof | {"code": code, "grant_type": "authorization_code"})
        if not tokens.get("refresh_token"):
            raise YouTubeError("오프라인 접근 권한을 허용한 뒤 다시 연결하세요.")
        channel = self.channel(tokens["access_token"])
        self.vault.write("account", client | {"refresh_token": tokens["refresh_token"], "channel": channel})
        return channel

    def access(self, saved: dict) -> str:
        form = {key: saved[key] for key in ("client_id", "client_secret", "refresh_token")}
        return self.token(form | {"grant_type": "refresh_token"})["access_token"]

    def disconnect(self):
        saved = self.vault.read("account")
        if not saved:
            return True
        try:
            reply = self.transport.request("POST", "https://oauth2.googleapis.com/revoke",
                                           {"Content-Type": "application/x-www-form-urlencoded"},
                                           urlencode({"token": saved["refresh_token"]}).encode())
            return reply.status in (200, 400)
        except NetworkError:
            return False
        finally:
            self.vault.forget("account")


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
