import argparse
import sys
import time
from urllib.parse import quote

import requests

from linkedin.authenticate import (
    LINKEDIN_API_VERSION,
    REQUEST_TIMEOUT,
    get_valid_access_token,
    get_member_urn,
)
from shared.posting import read_post_text, validate_media

# A post that just went through shows up in your recent posts with a timestamp inside this window
RECENT_POST_SECONDS = 15 * 60

_LITTLE_RESERVED = set('\\|{}@[]()<>#*_~')


def escape_little_text(text):
    """Backslash-escape LinkedIn little-text-format reserved characters."""
    return "".join("\\" + c if c in _LITTLE_RESERVED else c for c in text)


def upload_image_asset(access_token, author_urn, file_path):
    """Registers and uploads a local image to LinkedIn, returning its asset URN."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Restli-Protocol-Version": "2.0.0",
        "LinkedIn-Version": LINKEDIN_API_VERSION,
        "Content-Type": "application/json"
    }
    
    # Step 1: Register the image upload
    register_url = "https://api.linkedin.com/v2/images?action=initializeUpload"
    register_payload = {
        "initializeUploadRequest": {
            "owner": author_urn
        }
    }
    
    reg_response = requests.post(register_url, json=register_payload, headers=headers, timeout=REQUEST_TIMEOUT)
    reg_response.raise_for_status()
    
    reg_data = reg_response.json()["value"]
    upload_url = reg_data["uploadUrl"]
    image_urn = reg_data["image"]
    
    # Step 2: Upload the binary image file
    with open(file_path, "rb") as f:
        upload_headers = {"Authorization": f"Bearer {access_token}"}
        upload_response = requests.put(upload_url, data=f, headers=upload_headers, timeout=REQUEST_TIMEOUT)
        upload_response.raise_for_status()
        
    return image_urn

def create_post(text_content, image_paths=None, link_details=None):
    """
    Creates a LinkedIn post with text content.
    Supports either multiple images OR a rich link preview.
    
    :param text_content: Body text of the post.
    :param image_paths: List of local image file paths.
    :param link_details: Dict containing 'url', 'title', 'description', and optional local 'thumbnail_path'.
    """
    access_token = get_valid_access_token()
    author_urn = get_member_urn(access_token)
    
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Restli-Protocol-Version": "2.0.0",
        "LinkedIn-Version": LINKEDIN_API_VERSION,
        "Content-Type": "application/json"
    }
    
    # Construct the base post payload
    payload = {
        "author": author_urn,
        "commentary": escape_little_text(text_content),
        "visibility": "PUBLIC",
        "lifecycleState": "PUBLISHED",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": []
        }
    }
    
    # Scenario A: Handle Rich Link Attachment
    if link_details:
        article_block = {
            "source": link_details["url"],
            "title": link_details.get("title", ""),
            "description": link_details.get("description", "")
        }
        
        # If a custom thumbnail image path is provided, upload it first
        if link_details.get("thumbnail_path"):
            print(f"Uploading link thumbnail: {link_details['thumbnail_path']}...")
            thumb_urn = upload_image_asset(access_token, author_urn, link_details["thumbnail_path"])
            article_block["thumbnail"] = thumb_urn
            
        payload["content"] = {"article": article_block}
        
    # Scenario B: Handle Multi-Image Attachment (Only if no link is provided)
    elif image_paths:
        image_urns = []
        for path in image_paths:
            print(f"Uploading {path}...")
            urn = upload_image_asset(access_token, author_urn, path)
            image_urns.append(urn)
            
        payload["content"] = {
            "multiImage": {
                "images": [{"id": urn} for urn in image_urns]
            }
        }
    
    # Publish the post
    post_url = "https://api.linkedin.com/v2/posts"
    try:
        response = requests.post(post_url, json=payload, headers=headers, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as e:
        # The request may have reached LinkedIn before the connection failed
        return resolve_unclear_post(headers, author_urn, text_content, f"no answer from LinkedIn ({e})")

    if response.status_code == 201:
        post_id = response.headers.get("x-linkedin-id")
        print("Post created successfully!")
        if post_id:
            print(f"Link: {post_link(post_id)}")
        return post_id
    if response.status_code >= 500:
        return resolve_unclear_post(headers, author_urn, text_content, f"LinkedIn answered HTTP {response.status_code}")
    print(f"Failed to create post: {response.status_code} - {response.text}")
    return None


def post_link(post_id):
    return f"https://www.linkedin.com/feed/update/{post_id}/"


def resolve_unclear_post(headers, author_urn, text_content, why):
    """
    After an unclear outcome, looks for the post among your latest ones. Found: success with its link.
    Not found: failure. Can't tell (the API may not let this app read posts): says the post may exist.
    """
    print(f"Unclear whether the post went through: {why}. Checking your recent posts...", file=sys.stderr)
    try:
        response = requests.get(
            f"https://api.linkedin.com/rest/posts?author={quote(author_urn, safe='')}&q=author&count=10",
            headers={k: v for k, v in headers.items() if k != "Content-Type"},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        elements = response.json().get("elements", [])
    except (requests.RequestException, ValueError) as e:
        print(f"Could not check ({e}). The post may have posted: check your LinkedIn profile before retrying.", file=sys.stderr)
        raise SystemExit(2)

    wanted = " ".join(escape_little_text(text_content).split())[:60]
    cutoff_ms = (time.time() - RECENT_POST_SECONDS) * 1000
    for post in elements:
        if " ".join((post.get("commentary") or "").split()).startswith(wanted) and post.get("createdAt", 0) >= cutoff_ms:
            print("Post found on your profile, so it did go through.")
            print(f"Link: {post_link(post['id'])}")
            return post["id"]
    print("The post is not on your profile, so it was not posted. Safe to retry.")
    return None


def main():
    parser = argparse.ArgumentParser(description="Publish a post to LinkedIn.")
    parser.add_argument("text", nargs="?", default=None, help="Post text content.")
    parser.add_argument("-f", "--file", help="Path to text file with post content.")
    parser.add_argument("-i", "--images", nargs="+", help="Path(s) to local image file(s) to attach.")
    parser.add_argument("--url", help="Rich link URL.")
    parser.add_argument("--title", default="", help="Rich link title.")
    parser.add_argument("--description", default="", help="Rich link description.")
    parser.add_argument("--thumbnail", help="Rich link thumbnail image path.")

    args = parser.parse_args()

    try:
        text = read_post_text(args.text, file=args.file)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if not text:
        parser.error("Must provide post text as argument, via -f/--file, or via stdin.")

    # Check the files before anything is uploaded
    try:
        image_paths = [str(p) for p in validate_media(args.images, "image")]
        thumbnail = str(validate_media([args.thumbnail], "image")[0]) if args.thumbnail else None
    except (FileNotFoundError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    link_details = None
    if args.url and args.images:
        parser.error("--images and --url cannot be combined (LinkedIn posts take images or a link preview, not both).")
    if args.url:
        link_details = {
            "url": args.url,
            "title": args.title,
            "description": args.description,
        }
        if thumbnail:
            link_details["thumbnail_path"] = thumbnail

    post_id = create_post(text_content=text, image_paths=image_paths or None, link_details=link_details)
    if not post_id:
        sys.exit(1)


if __name__ == "__main__":
    main()