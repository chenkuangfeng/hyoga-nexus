"""首次部署生成本地独立配置。绝不覆盖已存在的密钥或数据库密码。"""
import base64
import os
import secrets

password = secrets.token_hex(24)
master = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
with os.fdopen(os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
    f.write(f"POSTGRES_PASSWORD={password}\nGUANLAN_MASTER_KEY={master}\n")
    f.write(f"GUANLAN_DATABASE_URL=postgresql://guanlan:{password}@127.0.0.1:5432/guanlan\n")
    f.write("GUANLAN_SECURE_COOKIE=false\n")
