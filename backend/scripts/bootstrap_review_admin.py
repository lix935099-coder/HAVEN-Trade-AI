"""Generate the first administrator without printing credentials."""
import json
import secrets
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from psycopg2.extensions import make_dsn
from backend.services.product_store import ProductStore
from backend.services.review_auth import ReviewAuth


def main():
    root=Path(__file__).resolve().parents[2]/'.local-data'
    settings=json.loads((root/'database.json').read_text(encoding='utf-8'))
    auth=ReviewAuth(ProductStore(make_dsn(**settings)))
    if auth.has_admin():
        print('Administrator already exists; credentials unchanged.')
        return
    password=secrets.token_urlsafe(24)
    user=auth.create_user(None,'admin','Local administrator',password,'admin',bootstrap=True)
    if user is None:
        print('Administrator already exists; credentials unchanged.')
        return
    output=root/'review-admin.json'
    output.write_text(json.dumps({'username':'admin','password':password},indent=2),encoding='utf-8')
    print(f'Administrator credentials saved to {output}')

if __name__=='__main__': main()
