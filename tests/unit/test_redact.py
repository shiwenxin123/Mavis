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


def test_redact_data_masks_values_by_sensitive_key_name():
    secret = "Q7zX9cV2bN4mK8pL6tR3"
    payload = {
        "DB_PASSWORD": secret,
        "GITHUB_TOKEN": secret,
        "OPENAI_API_KEY": secret,
        "PATH": "C:\\Windows",
    }
    output = redact_data(payload)
    assert secret not in repr(output)
    assert secret[4:12] not in repr(output)
    assert output["PATH"] == "C:\\Windows"


def test_redacts_json_style_key_value():
    secret = "Q7zX9cV2bN4mK8pL6tR3"
    output = redact(f'"password": "{secret}"')
    assert secret not in output
    assert secret[4:12] not in output


def test_redacts_json_style_without_spaces():
    secret = "Q7zX9cV2bN4mK8pL6tR3"
    output = redact(f'"token":"{secret}"')
    assert secret not in output
    assert secret[4:12] not in output


def test_redacts_base64_and_jwt_alphabet():
    secret = "AbCd+Ef/Gh==.IjKl:MnOp"
    output = redact(f"secret={secret}")
    assert secret not in output
    assert secret[4:12] not in output


def test_redacts_aws_secret_access_key():
    secret = "Q7zX9cV2bN4mK8pL6tR3"
    output = redact(f"AWS_SECRET_ACCESS_KEY={secret}")
    assert secret not in output
    assert secret[4:12] not in output
    assert output.startswith("AWS_SECRET_ACCESS_KEY=")


def test_redacts_space_separated_password():
    secret = "supersecretvalue1"
    output = redact(f"password {secret}")
    assert secret not in output
    assert secret[4:12] not in output
    assert output.startswith("password ")


def test_redacts_password_inside_credential_url():
    secret = "supersecretvalue1"
    output = redact(f"postgres://appuser:{secret}@db.example.com/app")
    assert secret not in output
    assert secret[4:12] not in output
    assert output.startswith("postgres://appuser:")
    assert "@db.example.com/app" in output


def test_redacts_database_url_assignment():
    secret = "supersecretvalue1"
    output = redact(f"DATABASE_URL=postgres://user:{secret}@host/db")
    assert secret not in output
    assert secret[4:12] not in output


def test_redact_data_masks_dsn_and_uri_keys():
    secret = "supersecretvalue1"
    payload = {
        "DATABASE_URL": f"postgresql://u:{secret}@h/db",
        "CONNECTION_URI": f"redis://u:{secret}@h:6379/0",
        "DSN": f"mysql://u:{secret}@h/db",
        "PATH": "C:\\Windows",
    }
    output = redact_data(payload)
    assert secret not in repr(output)
    assert secret[4:12] not in repr(output)
    assert output["PATH"] == "C:\\Windows"
