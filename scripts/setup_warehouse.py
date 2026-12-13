"""Create local dev credentials once. Never prints or overwrites a secret."""
from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parents[1]


def main():
    path = ROOT / '.env.local'
    if path.exists():
        print('Local warehouse configuration already exists; preserved.')
        return
    password = secrets.token_urlsafe(24)
    with path.open('x', encoding='utf-8') as stream:
        stream.write('REVIEWLENS_DB_PASSWORD=' + password + '\n')
        stream.write('REVIEWLENS_DSN=postgresql://reviewlens:' + password + '@127.0.0.1:15432/reviewlens\n')
    print('Created .env.local for the local development database; credentials are not displayed.')


if __name__ == '__main__':
    main()
