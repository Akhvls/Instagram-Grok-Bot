from urllib.parse import urlsplit

from patchright.sync_api import Error, TimeoutError, sync_playwright

from .attributes import choose_attributes
from .modes import choose_mode
from .modes.tools.chat_memory import edit_group_memory, remember_group
from .modes.tools.sites_profile import HIDE_CRASH_RESTORE_BUBBLE, browser_args, close_context, proxy_settings
from .modes.tools.story_mentions import accept_group_requests, read_inbox_groups
from .profiles import INSTAGRAM_USERNAME, instagram_account_id, read_instagram_username, save_instagram_username


INSTAGRAM_URL = "https://www.instagram.com/"


def check_login(page):
    login_button = page.get_by_role(
        "button", name="Log In", exact=True
    ).filter(visible=True)
    password_field = page.get_by_label("Password", exact=True).filter(visible=True)
    login_screen = (
        page.locator("body")
        .filter(has=login_button)
        .filter(has=password_field)
    )
    inbox_link = page.locator('a[href="/direct/inbox/"]').filter(visible=True)
    dialog = page.get_by_role("dialog").filter(visible=True)

    try:
        login_screen.or_(inbox_link).or_(dialog).first.wait_for(state="visible", timeout=5000)
    except TimeoutError:
        return "unknown"

    location = urlsplit(page.url)
    if location.scheme != "https" or location.hostname not in ("www.instagram.com", "instagram.com"):
        return "unknown"

    sees_login_screen = login_screen.count() > 0
    sees_inbox_link = inbox_link.count() > 0
    if dialog.count() > 0:
        return "unknown"
    if sees_login_screen and not sees_inbox_link:
        return "logged_out"
    if sees_inbox_link and not sees_login_screen:
        return "logged_in"
    return "unknown"


def wait_for_login(page):
    while not page.is_closed():
        try:
            status = check_login(page)
        except Error:
            if page.is_closed():
                break
            raise

        if status == "logged_in":
            return True
        if status == "logged_out":
            print("Sign in to Instagram in the browser window.")
        else:
            print("Instagram sign-in hasn't been confirmed. Finish any prompts in the browser.")

        answer = input("Press Enter to recheck, or type q to quit: ").strip().lower()
        if answer == "q":
            return False

    print("The Instagram browser tab was closed.")
    return False


def find_instagram_username(page):
    # The sidebar contains the signed-in account. The main feed also links to other profiles.
    profile_pictures = page.locator(
        'a:not(main a, [role="main"] a) img[alt$="\'s profile picture"]'
    ).filter(visible=True)
    try:
        profile_pictures.first.wait_for(state="visible", timeout=3000)
    except TimeoutError:
        return None

    usernames = set()
    for alt, href in profile_pictures.evaluate_all(
        "images => images.map(image => [image.alt, image.closest('a').getAttribute('href')])"
    ):
        username = alt.removesuffix("'s profile picture")
        if INSTAGRAM_USERNAME.fullmatch(username) and href == f"/{username}/":
            usernames.add(username)
    if len(usernames) == 1:
        return usernames.pop()
    return None


def discover_groups_at_startup(page, account_root, account_id):
    def same_account():
        return not page.is_closed() and instagram_account_id(page) == account_id

    print("Checking Instagram for new group chats.", flush=True)
    try:
        for target, title in accept_group_requests(page, same_account):
            remember_group(account_root, target, title)
            print(f"Accepted group chat {title!r}. It is available in Group chat memory.", flush=True)
        if same_account():
            for target, title in read_inbox_groups(page):
                if not same_account():
                    break
                if remember_group(account_root, target, title):
                    print(f"Found group chat {title!r}. It is available in Group chat memory.", flush=True)
    except (Error, ValueError) as error:
        if not page.is_closed():
            print(f"The group chat check was incomplete. {str(error).splitlines()[0]}", flush=True)
    if page.is_closed():
        return False
    if not same_account():
        print("The signed-in Instagram account changed during startup.", flush=True)
        return False
    return True


def run_instagram(profile_dir):
    with sync_playwright() as playwright:
        try:
            kwargs = {}
            proxy = proxy_settings()
            if proxy:
                kwargs["proxy"] = proxy
                kwargs["ignore_https_errors"] = True
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                headless=False,
                service_workers="block",
                args=browser_args(profile_dir),
                **kwargs,
            )
        except Error as error:
            print(f"Could not open profile '{profile_dir.name}'. {str(error).splitlines()[0]}")
            return

        try:
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.goto(INSTAGRAM_URL, wait_until="domcontentloaded", timeout=15000)
            except Error:
                print("Instagram didn't finish loading. Check the browser window.")

            if wait_for_login(page):
                previous_username = read_instagram_username(profile_dir)
                account_id = instagram_account_id(page)
                username = find_instagram_username(page)
                if instagram_account_id(page) != account_id:
                    account_id = username = None
                if username:
                    save_instagram_username(profile_dir, username)
                print(f"Instagram is signed in for profile '{profile_dir.name}'.")
                edit_memory = None
                if username and account_id:
                    account_root = profile_dir / "memory" / "account-ids" / account_id
                    if not discover_groups_at_startup(page, account_root, account_id):
                        return
                    edit_memory = lambda: edit_group_memory(account_root)
                attributes = choose_attributes(edit_memory)
                if attributes is None:
                    return
                mode = choose_mode()
                if mode is not None:
                    attributes.apply(page)
                    if not page.is_closed():
                        mode.run(page, profile_dir, username=username, account_id=account_id,
                                 previous_username=previous_username, chromium=playwright.chromium)
        finally:
            close_context(context)
