"""파일 인코딩: 읽기는 UTF-8 → 실패하면 cp949(EUC-KR), 쓰기는 항상 UTF-8.
MCP 서버를 실제 프로세스로 띄워 cp949·BOM 파일을 읽고 한글을 UTF-8 JSON-RPC 로 내보내는지도 확인한다."""
import json
import os
import subprocess
import sys
from datetime import datetime
from decimal import Decimal

import pytest

from toss_utils.config import Settings, load_dotenv
from toss_utils.safety.policy import KST, Ledger, Policy
from toss_utils.textio import read_lines, read_text

KO = "삼성전자 매수 메모"


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp949", "euc-kr"])
def test_read_text_fallback(tmp_path, enc):
    p = tmp_path / "a.txt"
    p.write_bytes(KO.encode(enc))
    assert read_text(p) == KO


def test_read_text_rejects_undecodable(tmp_path):
    p = tmp_path / "bin"
    p.write_bytes(b"\xff\xff\xff")          # UTF-8 도 cp949 도 아님 → 조용히 깨뜨리지 않고 오류
    with pytest.raises(UnicodeDecodeError):
        read_text(p)


def test_read_lines_mixed_encodings(tmp_path):
    p = tmp_path / "log.jsonl"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"m": KO}, ensure_ascii=False).encode("utf-8") + b"\r\n"
                  + json.dumps({"m": "취소"}, ensure_ascii=False).encode("cp949") + b"\n\n")
    assert [json.loads(x)["m"] for x in read_lines(p)] == [KO, "취소"]


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp949"])
def test_dotenv_korean_comment(tmp_path, monkeypatch, enc):
    for k in ("TOSS_CLIENT_ID", "TOSS_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    p = tmp_path / ".env"
    p.write_bytes(f"# 토스증권 키 ({enc})\nTOSS_CLIENT_ID=tsck_live_x\nTOSS_CLIENT_SECRET='s'\n".encode(enc))
    load_dotenv(p)
    assert os.environ["TOSS_CLIENT_ID"] == "tsck_live_x" and os.environ["TOSS_CLIENT_SECRET"] == "s"


def test_policy_and_settings_read_cp949_write_utf8(tmp_path):
    (tmp_path / "policy.json").write_bytes(json.dumps({"denied_symbols": ["삼성전자"]}, ensure_ascii=False).encode("cp949"))
    pol = Policy.load(tmp_path)
    assert pol.denied_symbols == ["삼성전자"]
    pol.save(tmp_path)                                         # 다시 저장하면 UTF-8
    (tmp_path / "policy.json").read_bytes().decode("utf-8")
    (tmp_path / "config.json").write_bytes(json.dumps({"memo": "기본 계좌"}, ensure_ascii=False).encode("cp949"))
    s = Settings(tmp_path)
    assert s.get("memo") == "기본 계좌"
    s.set("account_seq", 1)
    assert json.loads((tmp_path / "config.json").read_bytes().decode("utf-8"))["memo"] == "기본 계좌"


def test_ledger_mixed_lines(tmp_path):
    today = datetime.now(KST).date().isoformat()
    (tmp_path / "ledger.jsonl").write_bytes(
        json.dumps({"date": today, "est_krw": 1000, "memo": "이전 버전"}, ensure_ascii=False).encode("cp949") + b"\n")
    Ledger(tmp_path).add(est_krw=2000, memo="새 기록")        # UTF-8 로 이어 쓰기
    assert Ledger(tmp_path).today_krw() == Decimal(3000)


# ---------------------------------------------------------------- MCP 서버 (실제 프로세스)
needs_mcp = pytest.mark.skipif(__import__("importlib").util.find_spec("mcp") is None, reason="mcp 미설치")


@needs_mcp
@pytest.mark.parametrize("env_enc", ["cp949", "utf-8-sig"])
def test_mcp_stdio_reads_cp949_files_and_emits_utf8(tmp_path, env_enc):
    home = tmp_path / "home"
    home.mkdir()
    today = datetime.now(KST).date().isoformat()
    # 자격증명은 TOSS_HOME/.env 에서만 (cp949 또는 BOM 붙은 UTF-8, 한글 주석)
    (home / ".env").write_bytes("# 토스증권 Open API 키\nTOSS_CLIENT_ID=tsck_live_x\nTOSS_CLIENT_SECRET=y\n".encode(env_enc))
    (home / "policy.json").write_bytes(json.dumps({"denied_symbols": ["삼성전자"]}, ensure_ascii=False).encode("cp949"))
    (home / "ledger.jsonl").write_bytes(
        json.dumps({"date": today, "est_krw": 1500, "memo": "이전 기록"}, ensure_ascii=False).encode("cp949") + b"\n"
        + json.dumps({"date": today, "est_krw": 500, "memo": "새 기록"}, ensure_ascii=False).encode("utf-8") + b"\n")

    envv = {k: v for k, v in os.environ.items()
            if k not in ("TOSS_CLIENT_ID", "TOSS_CLIENT_SECRET", "PYTHONUTF8", "PYTHONIOENCODING")}
    envv["TOSS_HOME"] = str(home)                              # 시스템 기본 인코딩(한국어 Windows 는 cp949) 그대로
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_trading_policy", "arguments": {}}},
    ]
    p = subprocess.Popen([sys.executable, "-m", "toss_utils.mcp_server"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=envv, cwd=tmp_path)  # 바이트로 받는다
    try:
        for m in msgs:
            p.stdin.write((json.dumps(m, ensure_ascii=False) + "\n").encode("utf-8"))
            p.stdin.flush()
        reply = None
        while reply is None:
            raw = p.stdout.readline()
            assert raw, p.stderr.read().decode("utf-8", "replace")
            msg = json.loads(raw.decode("utf-8"))              # UTF-8 이 아니면 여기서 실패
            if msg.get("id") == 2:
                reply = msg
    finally:
        p.kill()
    assert "error" not in reply, reply
    res = reply["result"]
    assert not res.get("isError"), res
    data = json.loads(res["content"][0]["text"])
    assert data["ok"], data
    assert data["result"]["policy"]["denied_symbols"] == ["삼성전자"]
    assert data["result"]["today_used_krw"] == "2000"


def test_cli_reads_credentials_from_home_dotenv(tmp_path, monkeypatch):
    """.env 가 사용자 홈(~/.env)에만 있어도 CLI 가 자격증명을 찾는다. 아무 데도 없으면 설정 오류(1)."""
    from toss_utils.cli import main as cli_main
    home, cwd = tmp_path / "home", tmp_path / "cwd"
    home.mkdir(), cwd.mkdir()
    for k in ("TOSS_CLIENT_ID", "TOSS_CLIENT_SECRET", "TOSS_HOME"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TOSS_HOME", str(tmp_path / "toss_home"))
    monkeypatch.setenv("USERPROFILE", str(home)), monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(cwd)
    try:
        assert cli_main(["policy", "show"]) == 1                               # .env 가 어디에도 없음
        (home / ".env").write_text("TOSS_CLIENT_ID=tsck_test\nTOSS_CLIENT_SECRET=tssk_test\n", encoding="utf-8")
        assert cli_main(["policy", "show"]) == 0                               # 홈의 .env 사용
    finally:                                                                   # load_dotenv 가 os.environ 에 직접 넣은 값 정리
        for k in ("TOSS_CLIENT_ID", "TOSS_CLIENT_SECRET"):
            os.environ.pop(k, None)
