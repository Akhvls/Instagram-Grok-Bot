import os
import re
import subprocess
import sys
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs, unquote, urlsplit

from patchright.sync_api import Error, TimeoutError, sync_playwright


SITES_PROFILE = Path(__file__).resolve().with_name("sites-profile")
GOOGLE_ACCOUNT = "https://myaccount.google.com/?hl=en"
GOOGLE_SIGN_IN = "https://accounts.google.com/"
CHROMIUM_ACCOUNT = "chrome://settings/people"
HIDE_CRASH_RESTORE_BUBBLE = "--hide-crash-restore-bubble"
ACCOUNT_NAME = re.compile(r"^Google Account:\s*.+\(([^\s()@]+@[^\s()@]+)\)\s*$", re.I)
CHROMIUM_ACCOUNT_NAME = re.compile(r"(?:^|\s)([^\s@]+@[^\s@]+\.[^\s@]+)\s*$", re.I)
MAC_QUIT_BROWSER = """ObjC.import('AppKit');
function run(args) {
    let browser = $.NSRunningApplication.runningApplicationWithProcessIdentifier(Number(args[0]));
    if (!browser.terminate) throw new Error('Could not request a normal browser quit');
}
"""
GOOGLE_PROFILE_SCOPES = {
    "openid", "email", "profile",
    "https://www.googleapis.com/auth/userinfo.email", "https://www.googleapis.com/auth/userinfo.profile",
}


def proxy_settings():
    raw = next((os.environ[name] for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy") if os.environ.get(name)), "")
    if not raw:
        return None
    parsed = urlsplit(raw)
    if not parsed.hostname:
        return None
    server = f"{parsed.scheme or 'http'}://{parsed.hostname}"
    if parsed.port:
        server = f"{server}:{parsed.port}"
    settings = {"server": server}
    if parsed.username:
        settings["username"] = unquote(parsed.username)
    if parsed.password:
        settings["password"] = unquote(parsed.password)
    bypass = os.environ.get("NO_PROXY") or os.environ.get("no_proxy")
    if bypass:
        settings["bypass"] = bypass
    return settings


def browser_args(profile_dir, include_user_data_dir=True):
    args = ["--no-first-run", "--no-default-browser-check", HIDE_CRASH_RESTORE_BUBBLE]
    if include_user_data_dir:
        args.insert(0, f"--user-data-dir={profile_dir}")
    proxy = proxy_settings()
    if proxy:
        args.append("--disable-quic")
        args.append(f"--proxy-server={proxy['server']}")
        spki = os.environ.get("BABU_EGRESS_CA_SPKI")
        if spki:
            args.append(f"--ignore-certificate-errors-spki-list={spki}")
    if sys.platform == "linux" and os.geteuid() == 0:
        # Chromium refuses to start as root (as in Babu's Docker container) unless its sandbox is off.
        args.append("--no-sandbox")
    return args


def open_sites_browser(chromium, executable, profile_dir):
    kwargs = {}
    return chromium.launch_persistent_context(
        profile_dir, executable_path=executable, headless=False, no_viewport=True,
        ignore_default_args=True, args=[*browser_args(profile_dir, include_user_data_dir=False), "--remote-debugging-pipe", "about:blank"],
        **kwargs,
    )


def browser_driver_disconnected(error):
    return str(error).strip().endswith("Connection closed while reading from the driver")


def close_context(context):
    try:
        context.close()
    except Exception as error:
        if not browser_driver_disconnected(error):
            raise


def remember_google_profile_consent(profile_dir=SITES_PROFILE):
    email = (profile_dir / ".google-account").read_text(encoding="utf-8").strip()
    preference = profile_dir / ".google-basic-consent"
    preference.touch(mode=0o600, exist_ok=True)
    preference.write_text(email + "\n", encoding="utf-8")


def google_profile_consent_is_approved(profile_dir, email):
    preference = profile_dir / ".google-basic-consent"
    return preference.is_file() and preference.read_text(encoding="utf-8").strip().casefold() == email.casefold()


def wait_for_human_verification(provider, challenge):
    if not challenge.count():
        return 0
    print(f"Complete {provider}’s CAPTCHA in Babu’s browser. Babu will continue when it clears.", flush=True)
    started = monotonic()
    challenge.first.wait_for(state="hidden", timeout=0)
    return monotonic() - started


def confirm_google_profile_consent(page, profile_dir, email, provider, client_id, scopes):
    if not google_profile_consent_is_approved(profile_dir, email):
        return False
    location = urlsplit(page.url)
    if (location.scheme, location.netloc, location.path) != ("https", "accounts.google.com", "/signin/oauth/id"):
        return False
    if not scopes or not scopes <= GOOGLE_PROFILE_SCOPES:
        return False
    if parse_qs(location.query).get("client_id") != [client_id]:
        return False
    title = page.get_by_role("heading", name=f"Sign in to {provider}", exact=True).filter(visible=True)
    share = page.get_by_role("heading", name=re.compile(r"^You.ll share this info about you$", re.I)).filter(visible=True)
    account = page.get_by_role("link", name=re.compile(rf"^{re.escape(email)} selected\. Switch account$", re.I))
    confirm = page.get_by_role("button", name="Continue", exact=True).filter(visible=True)
    if (title.count() == share.count() == account.filter(visible=True).count() == confirm.count() == 1
            and not page.get_by_role("checkbox").filter(visible=True).count()):
        confirm.click(timeout=5000)
        return True
    return False


def sign_in_manually(executable, profile_dir):
    print("Sign in to Google in Babu’s browser and connect the same account to Chromium.", flush=True)
    browser = subprocess.Popen(
        [executable, *browser_args(profile_dir), GOOGLE_SIGN_IN],
        stdin=subprocess.DEVNULL, start_new_session=True,
    )
    try:
        answer = input("Press Enter when you’re done, or type q to quit: ").strip().lower()
        return answer != "q"
    finally:
        close_setup_browser(browser)


def close_setup_browser(browser):
    if browser.poll() is not None:
        return
    try:
        if sys.platform == "darwin":
            # Ask the OS to quit only the browser process Babu started so it can save its profile.
            subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", MAC_QUIT_BROWSER, str(browser.pid)],
                           check=True, capture_output=True, timeout=5)
        else:
            browser.terminate()
        browser.wait(timeout=10)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        if browser.poll() is None:
            raise OSError("Babu couldn’t close its setup browser. Quit Chrome for Testing and run Babu again.") from error


def signed_in_email(page):
    """Return (email, reason). Email is None when not verified, and reason says why."""
    account = page.get_by_role("button", name=ACCOUNT_NAME).filter(visible=True)
    public_page = page.get_by_role("link", name="Go to your Google Account", exact=True).filter(visible=True)
    sign_in_form = page.get_by_role("heading", name="Sign in", exact=True).filter(visible=True)
    try:
        # A freshly started browser, such as in Docker, can take longer than usual to show the page.
        account.or_(public_page).or_(sign_in_form).first.wait_for(state="visible", timeout=15000)
    except TimeoutError:
        return None, "the account page didn’t show your account in time"

    location = urlsplit(page.url)
    if location.scheme != "https" or location.hostname != "myaccount.google.com":
        return None, "Google sent the browser to its sign-in page"
    if sign_in_form.count():
        return None, "Google showed its sign-in form"
    if public_page.count() and not account.count():
        return None, "Google showed its signed-out page"
    if account.count() != 1:
        return None, f"Babu expected one account button and found {account.count()}"
    label = account.get_attribute("aria-label", timeout=1500) or ""
    match = ACCOUNT_NAME.fullmatch(" ".join(label.split()))
    if not match:
        return None, "Babu couldn’t read the email on the account button"
    return match[1].casefold(), ""


def check_google_website(page):
    """Check the Google account page up to twice, reloading between tries. Return (email, reason)."""
    reason = ""
    for attempt in range(2):
        try:
            response = page.goto(GOOGLE_ACCOUNT, wait_until="domcontentloaded", timeout=20000)
        except Error as error:
            reason = f"the account page didn’t load ({str(error).splitlines()[0]})"
            continue
        if not (response and response.ok):
            reason = f"the account page returned status {response.status if response else 'none'}"
            continue
        email, reason = signed_in_email(page)
        if email:
            return email, ""
    return None, reason


def verify_chromium_account(page):
    page.goto(CHROMIUM_ACCOUNT, wait_until="domcontentloaded", timeout=12000)
    if page.url.rstrip("/") != CHROMIUM_ACCOUNT:
        return None
    settings = page.get_by_role("main").filter(has=page.get_by_role("heading", name="You and Google", exact=True))
    account = settings.get_by_role("link", name=CHROMIUM_ACCOUNT_NAME).filter(visible=True)
    account.first.wait_for(state="visible", timeout=5000)
    if account.count() != 1:
        return None
    match = CHROMIUM_ACCOUNT_NAME.search(" ".join(account.inner_text(timeout=1500).split()))
    if not match:
        # Chromium renders the account name and email in the settings link’s accessible name.
        match = CHROMIUM_ACCOUNT_NAME.search(account.aria_snapshot(timeout=1500).strip().removesuffix('"'))
    return match[1].casefold() if match else None


def verify_google_session(chromium, executable, profile_dir):
    try:
        # Match the standalone browser’s profile and keychain settings. The pipe is used only to read the account page.
        browser = open_sites_browser(chromium, executable, profile_dir)
    except Error as error:
        detail = str(error).splitlines()[0]
        raise OSError(f"Quit any other Babu browser using sites-profile and try again. {detail}") from error
    chromium_email = None
    try:
        page = browser.pages[0] if browser.pages else browser.new_page()
        email, reason = check_google_website(page)
        try:
            chromium_email = verify_chromium_account(page)
        except Error:
            pass
    finally:
        close_context(browser)
    return email, chromium_email, reason


def sign_in_issue(email, chromium_email, expected, reason=""):
    if not email:
        detail = f": {reason}" if reason else ""
        return f"Babu couldn’t verify your sign-in on the Google website{detail}."
    if not chromium_email:
        return "Google website sign-in is verified. Connect that account using the Chromium profile menu."
    if email != chromium_email:
        return "The Google website and Chromium are using different accounts. Connect the same account in both places."
    if expected and email != expected:
        return "Babu found a different Google account. Switch to the account you previously used."
    return ""


def ensure_sites_sign_in(profile_dir=SITES_PROFILE):
    # The previous setup used installed Chrome. Keep its data separate from the bundled browser’s profile.
    browser_dir = (profile_dir / "chromium").resolve()
    account_file = profile_dir / ".google-account"
    expected = account_file.read_text(encoding="utf-8").strip().casefold() if account_file.is_file() else None

    with sync_playwright() as playwright:
        chromium = playwright.chromium
        executable = Path(chromium.executable_path)
        if not executable.is_file():
            print("Babu needs its bundled Chromium browser. Run python -m patchright install chromium.", flush=True)
            return False

        profile_dir.mkdir(mode=0o700, exist_ok=True)
        browser_dir.mkdir(mode=0o700, exist_ok=True)
        email = None
        issue = ""
        if expected and (browser_dir / "Local State").is_file():
            email, chromium_email, reason = verify_google_session(chromium, executable, browser_dir)
            issue = sign_in_issue(email, chromium_email, expected, reason)
        while not email or issue:
            if issue:
                print(issue, flush=True)
            if not sign_in_manually(executable, browser_dir):
                return False
            email, chromium_email, reason = verify_google_session(chromium, executable, browser_dir)
            issue = sign_in_issue(email, chromium_email, expected, reason)

    if not expected:
        pending = account_file.with_suffix(".tmp")
        pending.write_text(email + "\n", encoding="utf-8")
        pending.replace(account_file)
    remember_google_profile_consent(profile_dir)
    print("Google website sign-in and Chromium profile connection verified for Babu’s AI sites profile.", flush=True)
    return True
