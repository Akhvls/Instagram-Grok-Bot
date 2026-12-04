import re
from urllib.parse import urlsplit

from patchright.sync_api import Error


def follow_profile(page, username):
    try:
        page.goto(f"https://www.instagram.com/{username}/", wait_until="domcontentloaded", timeout=15000)
        url = urlsplit(page.url)
        if url.hostname != "www.instagram.com" or url.path.strip("/").lower() != username:
            print(f"Follow skipped. Instagram didn't open @{username}.")
            return

        heading = page.get_by_role("heading", name=re.compile(rf"^{re.escape(username)}$", re.I))
        header = page.locator("header").filter(has=heading)
        action = header.get_by_role("button", name=re.compile(r"^(?:Follow(?: back)?|Following|Requested)$", re.I))
        action.wait_for(state="visible", timeout=8000)
        following = header.get_by_role("button", name="Following", exact=True)
        requested = header.get_by_role("button", name="Requested", exact=True)
        if following.is_visible():
            print(f"Already following @{username}.")
            return
        if requested.is_visible():
            print(f"Follow request already pending for @{username}.")
            return

        header.get_by_role("button", name=re.compile(r"^Follow(?: back)?$", re.I)).click(timeout=5000)
        following.or_(requested).wait_for(state="visible", timeout=8000)
        if requested.is_visible():
            print(f"Follow request sent to @{username}. Waiting for their approval.")
        else:
            print(f"Following @{username}.")
    except Error:
        print(f"Follow wasn't confirmed for @{username}. Check the profile before trying again.")
