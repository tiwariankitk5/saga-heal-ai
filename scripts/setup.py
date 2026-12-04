from pathlib import Path
import secrets
p=Path('.env')
if not p.exists():
    p.write_text(''.join(f'{k}={secrets.token_hex(24)}\n' for k in ['POSTGRES_PASSWORD','APP_DB_PASSWORD','KEYCLOAK_PASSWORD']))
