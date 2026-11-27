"""``redact`` 单元测试：密钥中间部分必须被掩码。"""

from marvis.utils.redact import redact, redact_data


def test_redacts_middle_of_secret():
    secret = "abcdefghijklmnop"
    output = redact(f"api_key={secret}")
    assert secret not in output
    assert secret[4:12] not in output
    assert output.startswith("api_key=")


def test_redacts_private_key_block():
    pem = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEA1234567890\n"
        "-----END RSA PRIVATE KEY-----"
    )
    output = redact(pem)
    assert "MIIEowIBAAKCAQEA1234567890" not in output
    assert "PRIVATE KEY" in output


def test_redacts_standalone_sk_token():
    token = "sk-a1b2c3d4e5f6g7h8"
    output = redact(f"Bearer {token}")
    assert token not in output
    assert token[3:11] not in output


def test_redact_data_is_recursive():
    secret = "abcdefghijklmnop"
    payload = {"items": [{"note": f"token={secret}"}], "count": 1}
    output = redact_data(payload)
    assert secret not in repr(output)
    assert output["count"] == 1
