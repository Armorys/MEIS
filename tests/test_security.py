import pytest

from meis.security import classify_risk, redact, scan_secrets

SECRET_SAMPLES = [
    "sk-proj-abcdefghijklmnopqrstuvwxyz0123456789",
    "sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789",
    "ghp_abcdefghijklmnopqrstuvwxyz0123456789ABCD",
    "github_pat_11ABCDEFG0aBcDeFgHiJkL_mNoPqRsTuVwXyZ1234567890",
    "AKIA" + "1234567890ABCDEF",
    "AIzaSyA12345678901234567890123456789012",
    "xoxb-123456789012-abcdefghijkl",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturepart123456",
    "Bearer abcdefghijklmnopqrstuvwxyz012345",
    "https://user:pass1234@host.internal/path",
    "postgres://user:pass1234@db.internal:5432/app",
    "-----BEGIN RSA PRIVATE KEY-----",
    "password: hunter2xyz",
    "密码是 hunter2xyz",
    "API_KEY=supersecretvalue123",
    "110101199001011234",
    "4111 1111 1111 1111",
]


@pytest.mark.parametrize("sample", SECRET_SAMPLES)
def test_secret_detected(sample):
    assert scan_secrets(sample), sample


@pytest.mark.parametrize(
    "sample",
    [
        "用户偏好中文沟通",
        "api_key = your-api-key-here",
        "password: <placeholder>",
        "这条规则禁止删除文件，也禁止联网",
        "版本号 1.0.0 发布于 2026-12-13",
    ],
)
def test_no_false_positive(sample):
    assert scan_secrets(sample) == [], sample


def test_redact_hides_value():
    out = redact("token is ghp_abcdefghijklmnopqrstuvwxyz0123456789ABCD ok")
    assert "ghp_" not in out and "[REDACTED:" in out


def test_findings_never_include_value():
    for f in scan_secrets("password: hunter2xyz"):
        assert "hunter2" not in str(f.as_dict())


def test_risk_prohibition_not_high():
    risk, signals = classify_risk("patch", "步骤", "步骤\n禁止删除文件，禁止联网")
    assert risk == "medium" and signals == []


def test_risk_urllib_is_high():
    risk, signals = classify_risk("patch", "步骤", "步骤\nimport urllib.request; urllib.request.urlopen(u)")
    assert risk == "high" and "network" in signals


def test_risk_subprocess_and_delete():
    risk, signals = classify_risk("patch", "a", "a\nsubprocess.run(cmd)\nshutil.rmtree(p)")
    assert risk == "high"
    assert "shell-exec" in signals and "destructive" in signals


def test_create_always_high():
    risk, _ = classify_risk("create", "", "普通步骤")
    assert risk == "high"
