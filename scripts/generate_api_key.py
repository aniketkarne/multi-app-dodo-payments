"""
Generate an X-API-Key for an existing app.

Usage:
    python scripts/generate_api_key.py <app_name>

The key is printed once and stored in api_keys in the same format
/api key registration uses (pk_live_<app>_<random>, raw value stored —
what middleware/auth.py's verify_api_key looks up).
"""
import sys
import os

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import secrets

from sqlalchemy.orm import Session

from services.database import SessionLocal, AppRegistry, APIKey


def generate_api_key(db: Session, app_name: str, key_type: str = "LIVE"):
    """
    Mint an API key for an existing app.

    Returns:
        (APIKey row, raw key string)

    Raises:
        ValueError: if the app is not registered
    """
    app = db.query(AppRegistry).filter(
        AppRegistry.app_name == app_name
    ).first()

    if not app:
        raise ValueError(
            f"App '{app_name}' is not registered. "
            f"Run scripts/setup_sample_data.py first."
        )

    # Same format as /apps/register
    raw_key = f"pk_live_{app_name}_{secrets.token_urlsafe(32)}"
    api_key_prefix = f"pk_live_{app_name[:8]}"

    key_obj = APIKey(
        app_name=app_name,
        api_key=raw_key,
        api_key_prefix=api_key_prefix,
        key_type=key_type,
        scopes=["payments", "products", "credits"]
    )

    db.add(key_obj)
    db.commit()
    db.refresh(key_obj)

    return key_obj, raw_key


def main():
    if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
        print("Usage: python scripts/generate_api_key.py <app_name>")
        sys.exit(0 if len(sys.argv) == 2 else 1)

    app_name = sys.argv[1]
    db: Session = SessionLocal()

    try:
        key_obj, raw_key = generate_api_key(db, app_name)
        print("✅ API key generated")
        print(f"   App Name: {key_obj.app_name}")
        print(f"   Key Type: {key_obj.key_type}")
        print()
        print(f"   {raw_key}")
        print()
        print("⚠️  Save this key now — it is shown only once.")
    except ValueError as e:
        print(f"❌ {e}")
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
