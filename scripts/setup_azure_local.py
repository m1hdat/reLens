"""Create separate local SQL Server credentials; preserve existing configuration."""
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    (ROOT / 'tmp/azure').mkdir(parents=True, exist_ok=True)
    path = ROOT / '.env.azure.local'
    if path.exists():
        print('Existing Azure-local configuration preserved.')
        return
    with path.open('x', encoding='utf-8') as stream:
        stream.write('REVIEWLENS_SQLSERVER_PASSWORD=Aa1!' + secrets.token_urlsafe(24) + '\n')
    print('Created .env.azure.local; credentials are not displayed.')


if __name__ == '__main__':
    main()
