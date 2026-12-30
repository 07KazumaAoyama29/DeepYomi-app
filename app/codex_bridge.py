"""Codex CLI app-server (stdio). No shell, credential copy or API fallback."""
from __future__ import annotations

import base64
import functools
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from ai_contract import RESELECT, Stopped
from ai_errors import AIError, blocked, policy_notice
from app_paths import CONFIG_DIR as HOME

STAMP = HOME / "cli-check.json"
POLICY = Path(__file__).with_name("AGENTS.md")
DISABLED = ("shell_tool", "unified_exec", "apps", "multi_agent", "multi_agent_v2",
            "plugins", "memories", "hooks", "computer_use", "image_generation",
            "in_app_browser", "multi_environment_mcp")
START_FAILURE = "Codex を初期化できません。通常権限で CLI の状態と保存領域を確認してください。"
SESSION = "セッションを再開できません。履歴は残っています。再試行または新規セッションを選択してください。"
LOGIN = "Codex CLI で ChatGPT にログインし、接続を再確認してください。"


def _failure(error, fallback, *, sent, resume=None):
    """Use CodexErrorInfo when available. Never forward diagnostic text or details."""
    error = error if isinstance(error, dict) else {}
    data = error.get("data")
    detail = data if isinstance(data, dict) else error
    info = detail.get("codexErrorInfo", detail.get("codex_error_info"))
    if (policy_notice(error.get("message")) or policy_notice(detail.get("message"))
            or info in ("contentPolicyViolation", "content_policy_violation")):
        return blocked("Codex", explicit=True)
    status = None
    if isinstance(info, dict) and len(info) == 1:
        kind, details = next(iter(info.items()))
        if kind in ("httpConnectionFailed", "responseStreamConnectionFailed",
                    "responseStreamDisconnected", "responseTooManyFailedAttempts"):
            if isinstance(details, dict):
                status = details.get("httpStatusCode")
            if not status or status == 408:
                return AIError("network", "Codex の通信が中断しました。接続を確認してください。",
                               uncertain=sent)
    if info == "unauthorized" or status == 401:
        return AIError("auth_required", LOGIN)
    if status == 403:
        return AIError("permission", "Codex の利用権限を確認してください。")
    if info == "contextWindowExceeded" or status == 413:
        return AIError("input_too_long", "Codex の入力上限を超えました。本文・添付を減らすか、新しい議題で続けてください。")
    if info in ("invalidPrompt", "invalid_prompt"):
        return AIError("invalid_prompt", "Codex が入力を受け付けませんでした。送信内容を確認してください。")
    if info in ("usageLimitExceeded", "rateLimitExceeded", "sessionBudgetExceeded",
                "apiKeySpendLimitExceeded", "projectSpendLimitExceeded",
                "organizationSpendLimitExceeded", "gatewaySpendLimitExceeded") or status == 429:
        return AIError("rate_limit", "Codex の利用上限を確認し、時間を置いて再試行してください。")
    if info == "modelNotFound":
        return AIError("model_unavailable", RESELECT)
    if (info in ("serverOverloaded", "internalServerError", "flexUnavailable", "policyCapacityUnavailable")
            or isinstance(status, int) and 500 <= status < 600):
        return AIError("service", "Codex のサービスが応答できません。時間を置いて再試行してください。",
                       uncertain=sent and status in (502, 504))
    # Some CLI versions identify a missing local rollout only in the RPC message.
    if resume and error.get("message") in ("thread not found", f"thread not found: {resume}",
                                           f"no rollout found for thread id {resume}"):
        return AIError("session_missing", SESSION)
    return AIError("request", fallback)


def _search_path():
    # Finder and desktop launchers often lack the user's shell PATH. npm's
    # codex launcher also needs the corresponding node executable on PATH.
    folders = [p for p in os.get_exec_path() if Path(p).is_absolute()]
    if os.name == "posix":
        home = Path.home()
        folders.extend(str(home / p) for p in (".local/bin", ".npm-global/bin", ".volta/bin", ".cargo/bin"))
        folders.extend(("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/snap/bin"))
    return os.pathsep.join(dict.fromkeys(folders))


@functools.lru_cache(maxsize=1)
def executable():
    override = os.environ.get("DEEPYOMI_CODEX")
    if override:
        path = Path(override).expanduser()
        if (not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK)
                or os.name == "nt" and path.suffix.lower() != ".exe"):
            raise ValueError("DEEPYOMI_CODEX に Codex CLI の実行ファイルを絶対パスで指定してください。")
        return str(path)
    cli = shutil.which("codex.exe" if os.name == "nt" else "codex", path=_search_path())
    if not cli and sys.platform == "darwin":
        for folder in (Path("/Applications"), Path.home() / "Applications"):
            bundled = folder / "Codex.app/Contents/Resources/codex"
            if bundled.is_file() and os.access(bundled, os.X_OK):
                cli = str(bundled)
                break
    if not cli and os.name == "nt":
        # The Desktop app can put its bundled CLI on PATH only for its own child processes.
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        query = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command",
            "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation"],
            capture_output=True, timeout=12, env=clean_env(), creationflags=subprocess.CREATE_NO_WINDOW)
        location = query.stdout.decode("ascii", errors="ignore").strip()
        if location and Path(location).is_absolute():
            bundled = Path(location) / "app/resources/codex.exe"
            if bundled.is_file():
                cli = str(bundled)
    if not cli:
        raise ValueError("Codex CLI が見つかりません。PATH または DEEPYOMI_CODEX を確認してください。")
    return cli


def clean_env():
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           {"OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID",
            "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GOOGLE_API_KEY", "GEMINI_API_KEY"}}
    env["PATH"] = _search_path()
    if os.name == "posix" and env.get("DEEPYOMI_CODEX"):
        folder = Path(env["DEEPYOMI_CODEX"]).expanduser().parent
        if folder.is_absolute():
            env["PATH"] = str(folder) + os.pathsep + env["PATH"]
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        # PyInstaller adds its private libraries; the external CLI needs the system libraries.
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env.pop("LD_LIBRARY_PATH_ORIG")
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def check_login():
    cli = executable()
    def run(*args):
        return subprocess.run([cli, *args], capture_output=True, timeout=12,
                              env=clean_env(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    login = run("login", "status")
    if login.returncode or b"logged in using chatgpt" not in (login.stdout + login.stderr).lower():
        raise AIError("auth_required", LOGIN)
    return run("--version").stdout.decode().strip()


def command():
    args = [executable(), "app-server", "--stdio"]
    for feature in DISABLED:
        args.extend(["--disable", feature])
    for cfg in ('sandbox_mode="read-only"', 'approval_policy="never"', 'web_search="disabled"',
                'model_provider="openai"', 'notify=[]', 'project_doc_max_bytes=0'):
        args.extend(["-c", cfg])
    # Disable configured MCP servers for this process only. Never pass auth values.
    path = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "config.toml"
    if path.exists():
        cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        if "openai" in cfg.get("model_providers", {}) or cfg.get("openai_base_url"):
            raise ValueError("標準の ChatGPT 接続を確認できません。")
        for name in cfg.get("mcp_servers", {}):
            if not re.fullmatch(r"[\w-]+", name):
                raise ValueError("外部ツールの無効化を確認できません。")
            args.extend(["-c", f'mcp_servers.{name}.enabled=false'])
    return args


def instructions():
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    personal = ""
    for name in ("AGENTS.override.md", "AGENTS.md"):
        file = home / name
        if file.is_file():
            personal = file.read_text(encoding="utf-8-sig").strip()
            if personal:
                break
    return personal + "\n\n読書対話には以下の専用方針を優先してください。\n" + POLICY.read_text(encoding="utf8")


def fingerprint():
    # In a PyInstaller distribution the Python modules live inside the executable.
    code = Path(sys.executable if getattr(sys, "frozen", False) else __file__)
    with code.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256")
    digest.update(instructions().encode())
    digest.update(json.dumps([check_login(), command()]).encode())
    return digest.hexdigest()


def check_thread_tools(client, sid):
    """Check every registration in the actual thread before sending any input."""
    params = {"threadId": sid}
    seen = set()
    while True:
        page = client.call("mcpServerStatus/list", **params)
        for entry in page["data"]:
            state = entry.get("runtimeStatus") if isinstance(entry, dict) else None
            if state != "disabled":
                label = state if state in ("connected", "starting", "notStarted", "failed",
                                           "cancelled", "authenticationRequired") else "不明"
                raise ValueError(f"この議題の外部ツールの無効化を確認できません（状態 {label}）。資料は未送信です。")
        cursor = page.get("nextCursor")
        if cursor is None:
            return
        if not cursor or cursor in seen:
            raise ValueError("外部ツール一覧を最後まで確認できません。資料は未送信です。")
        seen.add(cursor)
        params["cursor"] = cursor


def environment_state(thread):
    if "environments" not in thread:
        return "missing"
    value = thread["environments"]
    if value is None:
        return "null"
    return f"count={len(value)}" if isinstance(value, list) else "invalid"


class Client:
    """One short-lived local app-server per request. Resume by explicit thread UUID."""
    def __init__(self, cwd, stop):
        self.stop = stop
        self.deadline = time.monotonic() + 300
        self.process = subprocess.Popen(command(), cwd=cwd, env=clean_env(), stdin=-1,
                                        stdout=-1, stderr=subprocess.DEVNULL,
                                        start_new_session=os.name == "posix",
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.events = queue.Queue()
        self.seq = 0
        self.turn_sent = False
        self.pending = []
        self.pump = threading.Thread(target=self._pump, daemon=True)
        self.pump.start()

    def _pump(self):
        try:
            with self.process.stdout as stream:
                for line in stream:
                    self.events.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            self.events.put(None)

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(2)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                # An npm launcher may have a native app-server child holding stdout.
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                self.process.kill()
            self.process.wait()
        # Let the reader release the pipe itself. Closing from here could block
        # when a launcher exits before its child has closed the inherited handle.
        self.pump.join(timeout=.5)

    def read(self):
        while time.monotonic() < self.deadline:
            if self.stop.is_set():
                raise Stopped()
            try:
                event = self.events.get(timeout=.15)
            except queue.Empty:
                continue
            if not event:
                if self.turn_sent:
                    raise AIError("protocol", "Codex との通信が中断しました。", uncertain=True)
                raise AIError("protocol", START_FAILURE)
            if "method" in event and "id" in event:
                raise ValueError("CLI が追加の操作を要求したため、許可せず停止しました。")
            return event
        raise AIError("protocol", "Codex がタイムアウトしました。", uncertain=self.turn_sent)

    def write(self, obj):
        self.process.stdin.write(json.dumps(obj, ensure_ascii=False).encode() + b"\n")
        self.process.stdin.flush()

    def call(self, method, **params):
        self.seq += 1
        self.turn_sent = method == "turn/start"
        try:
            self.write(dict(method=method, id=self.seq, params=params))
        except OSError:
            raise AIError("protocol", "Codex との通信が中断しました。", uncertain=self.turn_sent) from None
        while True:
            event = self.read()
            if event.get("id") == self.seq:
                if "error" in event:
                    resume = params.get("threadId") if method == "thread/resume" else None
                    raise _failure(event["error"], SESSION if resume else
                                   "Codex 処理失敗。接続・モデル・利用上限を確認してください。",
                                   sent=self.turn_sent, resume=resume)
                return event["result"]
            if method == "turn/start":
                self.pending.append(event)

    def initialize(self):
        self.call("initialize", clientInfo=dict(name="deepyomi", title="DeepYomi", version="1.0"),
                  capabilities=dict(experimentalApi=True))
        self.write(dict(method="initialized"))
        account = self.call("account/read", refreshToken=False)["account"]
        if not account or account["type"] != "chatgpt":
            raise AIError("auth_required", LOGIN)
        models = self.call("model/list", includeHidden=False)["data"]
        return [dict(id=m["model"], efforts=[o["reasoningEffort"] for o in m["supportedReasoningEfforts"]],
                     default=m["defaultReasoningEffort"], images="image" in m["inputModalities"])
                for m in sorted(models, key=lambda m: not m["isDefault"])
                if not m["hidden"] and m["supportedReasoningEfforts"]]

    def stream(self, sid, turn, emit):
        parts = {}
        searched = False
        failure = None
        try:
            while True:
                e = self.pending.pop(0) if self.pending else self.read()
                method, p = e.get("method"), e.get("params", {})
                if p.get("threadId") != sid or p.get("turnId", turn) != turn:
                    continue
                if method == "error" and p.get("turnId") == turn:
                    reason = _failure(p.get("error"), "", sent=True)
                    if reason.code == "policy_blocked":
                        # Don't wait for a generic turn failure or a CLI retry.
                        if p.get("willRetry") is not False:
                            self.interrupt(sid, turn)
                        raise reason
                    if p.get("willRetry") is False:
                        failure = p.get("error")
                if method == "item/agentMessage/delta":
                    key = p["itemId"]
                    parts[key] = parts.get(key, "") + p["delta"]
                    emit("text", "\n\n".join(parts.values()))
                if method in ("item/started", "item/completed"):
                    item = p["item"]
                    kind = item["type"]
                    if kind == "webSearch":
                        searched = True
                        emit("progress", "Web 検索中" if method == "item/started" else "回答を作成中")
                    elif kind == "agentMessage" and method == "item/completed":
                        parts[item["id"]] = item["text"]
                        emit("text", "\n\n".join(parts.values()))
                    elif kind == "contextCompaction":
                        # Codex owns the thread. Observe its compaction without
                        # starting another turn or changing the model threshold.
                        if method == "item/started":
                            emit("progress", "Codex が対話の文脈を圧縮中")
                        else:
                            emit("compacted", True)
                            emit("progress", "回答を作成中")
                    elif kind not in ("userMessage", "reasoning", "agentMessage", "plan"):
                        raise ValueError("許可していないツールを検出したため停止しました。")
                if method == "turn/completed" and p["turn"]["id"] == turn:
                    if p["turn"]["status"] != "completed" or not any(parts.values()):
                        raise _failure(p["turn"].get("error") or failure,
                                       "回答を完了できません。利用上限・モデル・接続を確認してください。", sent=True)
                    return "\n\n".join(parts.values()), searched
        except Stopped:
            self.interrupt(sid, turn)
            raise

    def interrupt(self, sid, turn):
        self.seq += 1
        try:
            self.write(dict(id=self.seq, method="turn/interrupt", params=dict(threadId=sid, turnId=turn)))
        except OSError:
            pass  # A closed pipe must not mask a cancellation or refusal.
        try:
            self.process.wait(.5)
        except subprocess.TimeoutExpired:
            pass


class Codex:
    def __init__(self):
        self.models = []
        self.notice = "AI は未接続です。右上の「保存先・AI設定」で「AIチャットの接続を確認」を押してください。"
        self.verified = None
        try:
            if STAMP.exists():
                data = json.loads(STAMP.read_bytes())
                if data["fingerprint"] == fingerprint():
                    self.verified = data["fingerprint"]
                    self.models = data["models"]
                    self.notice = "ChatGPT 接続 · AI に渡した内容はクラウドで処理されます。"
                    if data.get("basic"):
                        self.notice += " 基本対話のみ確認済み。画像・検索などは未確認です。"
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass

    def ask(self, prompt, *, model="", effort="", session=None, images=(), schema=None,
            stop=None, emit=lambda *_: None, persistent=False, probe_dir=None):
        if probe_dir is None and (not self.verified or self.verified != fingerprint()):
            raise ValueError("「保存先・AI設定」で Codex CLI の接続を再確認してください。")
        with tempfile.TemporaryDirectory(prefix="DeepYomi-") as tmp:
            cwd = str(probe_dir or tmp)
            client = Client(cwd, stop or threading.Event())
            try:
                models = client.initialize()
                if probe_dir is not None or self.verified:
                    self.models = models
                choice = next((m for m in models if not model or m["id"] == model), None)
                if not choice or effort and effort not in choice["efforts"]:
                    raise AIError("model_unavailable", RESELECT)
                if images and not choice["images"]:
                    raise ValueError("このモデルは画像を参照できません。モデルを変更してください。")
                model, effort = choice["id"], effort or choice["default"]
                request = prompt.rsplit("今回の発言\n", 1)[-1]
                explicit_search = not schema and bool(re.search(
                    r"検索|調査|調べて|出典|裏付け|ファクトチェック|ウェブ|web\b|search\b|最新情報", request, re.I))
                opts = dict(cwd=cwd, approvalPolicy="never", sandbox="read-only", model=model,
                            modelProvider="openai", useSearchMcp=False,
                            developerInstructions=instructions(),
                            config=dict(model_reasoning_effort=effort, web_search="disabled" if schema else "live"))
                if session:
                    result = client.call("thread/resume", threadId=session, excludeTurns=True, **opts)
                else:
                    result = client.call("thread/start", environments=[], ephemeral=not persistent, **opts)
                t = result["thread"]
                sid = t["id"]
                if probe_dir:
                    print("CLI診断", "resume" if session else "start", environment_state(t),
                          "readOnly=",result["sandbox"] == dict(type="readOnly",networkAccess=False),
                          "approvalNever=",result["approvalPolicy"]=="never",
                          "modelMatch=",result["model"]==model,"effortMatch=",result.get("reasoningEffort")==effort,flush=True)
                if t.get("environments") != [] and session and sid == session:
                    before = environment_state(t)
                    client.call("thread/settings/update",threadId=sid,environments=[])
                    t = client.call("thread/read",threadId=sid,includeTurns=False)["thread"]
                    if probe_dir:
                        print("CLI診断 更新後",environment_state(t),flush=True)
                    if t.get("id") != sid or t.get("environments") != []:
                        raise ValueError(f"CLI 隔離設定を確認できません。環境 {before} → {environment_state(t)}。資料は未送信です。")
                if t.get("environments") != []:
                    raise ValueError("CLI の隔離を確認できません。実行環境の無効化が未確認のため資料は未送信です。")
                if result.get("reasoningEffort") != effort or result["model"] != model:
                    raise AIError("model_unavailable", RESELECT)
                if (t.get("environments", "missing") != [] or result["sandbox"] != dict(type="readOnly", networkAccess=False)
                    or result["approvalPolicy"] != "never" or result["modelProvider"] != "openai"
                    or result["model"] != model or (session and sid != session)
                    or result.get("reasoningEffort") != effort):
                    raise ValueError("CLI の隔離・モデル・セッション設定が一致しないため、送信を中止しました。")
                check_thread_tools(client, sid)
                emit("session", sid)
                inputs = [dict(type="text", text=prompt, text_elements=[])]
                for file in images:
                    mime = {".jpg":"jpeg", ".jpeg":"jpeg", ".png":"png", ".webp":"webp"}[file.suffix.lower()]
                    inputs.append(dict(type="image", url=f"data:image/{mime};base64," + base64.b64encode(file.read_bytes()).decode()))
                started = client.call("turn/start", threadId=sid, input=inputs, model=model, effort=effort,
                                      environments=[], approvalPolicy="never", sandboxPolicy=result["sandbox"],
                                      outputSchema=schema, serviceTierForTurn="default")
                if started["turn"].get("status") == "failed":
                    raise _failure(started["turn"].get("error"), "Codex が入力を受け付けませんでした。", sent=True)
                answer, searched = client.stream(sid, started["turn"]["id"], emit)
                if schema:
                    try:
                        return json.loads(answer)
                    except ValueError:
                        raise ValueError("AI の構造化出力を読み取れません。再試行してください。") from None
                if searched or explicit_search:
                    if not searched:
                        answer += "\n\n※ Web 検索の実行は確認できません。"
                    elif not re.search(r"https?://", answer):
                        answer += "\n\n※ 検索結果の出典 URL は未確認です。"
                emit("search", searched)
                return answer
            finally:
                client.close()
