import os
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from shared.jsonio import read_json, write_json_atomic

# --- Configuration ---
REDIRECT_URI = "http://localhost:8080"
LINKEDIN_API_VERSION = os.getenv("LINKEDIN_API_VERSION", "202604")
REQUEST_TIMEOUT = 30  # seconds

# Dynamic path to save the token file in the script's directory
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(SCRIPT_DIR, "linkedin_tokens.json")

def client_credentials():
    """The LinkedIn app's (client ID, client secret) from the environment; fails fast if either is missing."""
    client_id, client_secret = os.getenv("LINKEDIN_CLIENT_ID"), os.getenv("LINKEDIN_CLIENT_SECRET")
    missing = [name for name, value in (("LINKEDIN_CLIENT_ID", client_id), ("LINKEDIN_CLIENT_SECRET", client_secret)) if not value]
    if missing:
        raise RuntimeError(
            f"Missing {' and '.join(missing)} in .env. Create a LinkedIn app at https://www.linkedin.com/developers/apps "
            "and copy its client ID and secret from the Auth tab."
        )
    return client_id, client_secret


def parse_redirect(value, expected_state):
    """
    The authorization code from the pasted redirect URL, after checking its `state` matches ours
    (guards against a forged redirect). A bare code is accepted too but can't be checked.
    """
    value = value.strip()
    if "code=" not in value:
        print("Warning: only a bare code was given, so the OAuth state could not be verified.")
        return value
    query = parse_qs(urlparse(value).query)
    if query.get("state", [None])[0] != expected_state:
        raise RuntimeError("LinkedIn redirect has a missing or wrong `state`; refusing to use its code. Start the setup again.")
    if "code" not in query:
        raise RuntimeError("LinkedIn redirect has no `code`. Start the setup again.")
    return query["code"][0]


def initialize_tokens():
    """
    Step 1 & 2: Handles the initial 3-legged OAuth flow using the OpenID
    and member social scopes to capture your 60-day access token.
    """
    client_id, client_secret = client_credentials()
    print("--- LinkedIn API Authorization Setup ---")

    state = secrets.token_urlsafe(16)
    auth_url = "https://www.linkedin.com/oauth/v2/authorization?" + urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "state": state,
        "scope": "openid profile w_member_social email",
    })
    
    print(f"\n1. Open this URL in your browser and authorize the app:\n{auth_url}\n")
    auth_code = parse_redirect(input("2. Paste the full redirected URL (or just its 'code' parameter): "), state)
    
    payload = {
        "grant_type": "authorization_code",
        "code": auth_code,
        "redirect_uri": REDIRECT_URI,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    
    print("\nExchanging code for 60-day access token...")
    response = requests.post("https://www.linkedin.com/oauth/v2/accessToken", data=payload, headers=headers, timeout=REQUEST_TIMEOUT)
    
    if response.status_code == 200:
        data = response.json()
        current_time = time.time()
        
        token_data = {
            "access_token": data["access_token"],
            "access_token_expires_at": current_time + data["expires_in"]
        }
        
        # An access token for your account: keep it owner-only (0600)
        write_json_atomic(TOKEN_FILE, token_data, indent=4, mode=0o600)
        print(f"Success! Access token securely saved to {TOKEN_FILE}.")
        return token_data
    else:
        print(f"Error initializing tokens: {response.status_code} - {response.text}")
        return None

def get_valid_access_token():
    """
    Retrieves the stored access token and runs a check against its expiration timestamp.
    """
    if not os.path.exists(TOKEN_FILE):
        print(f"Token file '{TOKEN_FILE}' not found. Initializing setup loop...")
        token_data = initialize_tokens()
        if not token_data:
            raise RuntimeError(
                "LinkedIn authorization failed: the authorization code could not be exchanged "
                "for an access token (see the error above). Re-run the setup and paste a fresh code."
            )
        return token_data["access_token"]

    tokens = read_json(TOKEN_FILE)

    current_time = time.time()
    remaining_days = (tokens["access_token_expires_at"] - current_time) / 86400
    
    print(f"Token Check: Token is valid for another {remaining_days:.2f} days.")
    
    if remaining_days < 5:
        print("\n" + "!"*60)
        print("⚠️ WARNING: Token is nearing expiration or has expired!")
        print(f"Please delete '{TOKEN_FILE}' and run this script manually")
        print("to refresh your browser authorization link session.")
        print("!"*60 + "\n")
        
    if remaining_days <= 0:
        raise Exception("Access token has completely expired. Manual re-authentication required.")
        
    return tokens["access_token"]

def get_member_urn(access_token):
    """
    The member URN for the stored token. Fetched once from the /v2/userinfo OpenID endpoint, then cached
    in the token file (it belongs to the token's account, and a new login rewrites the file).
    """
    tokens = read_json(TOKEN_FILE, {})
    if tokens.get("access_token") == access_token and tokens.get("member_urn"):
        return tokens["member_urn"]
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Restli-Protocol-Version": "2.0.0"
    }
    response = requests.get("https://api.linkedin.com/v2/userinfo", headers=headers, timeout=REQUEST_TIMEOUT)
    if response.status_code == 200:
        member_urn = f"urn:li:person:{response.json().get('sub')}"
        if tokens.get("access_token") == access_token:
            write_json_atomic(TOKEN_FILE, {**tokens, "member_urn": member_urn}, indent=4, mode=0o600)
        return member_urn
    else:
        raise Exception(f"Failed to fetch user URN: {response.status_code} - {response.text}")

if __name__ == "__main__":
    if not os.path.exists(TOKEN_FILE):
        initialize_tokens()
    else:
        # Raises if the token has expired, and prints how long it has left
        get_valid_access_token()