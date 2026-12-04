import curses
import fcntl
import os
import re
import sys


INSTAGRAM_USERNAME = re.compile(r"[A-Za-z0-9._]{1,30}")
USERNAME_FILE = ".instagram-username"


def instagram_account_id(page):
    ids = {cookie["value"] for cookie in page.context.cookies(["https://www.instagram.com/"])
           if cookie["name"] == "ds_user_id"}
    if len(ids) == 1:
        account_id = ids.pop()
        if re.fullmatch(r"[0-9]+", account_id):
            return account_id
    return None


def read_instagram_username(profile_dir):
    try:
        username = (profile_dir / USERNAME_FILE).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None
    if INSTAGRAM_USERNAME.fullmatch(username):
        return username
    return None


def save_instagram_username(profile_dir, username):
    username_file = profile_dir / USERNAME_FILE
    pending_file = username_file.with_suffix(".tmp")
    pending_file.write_text(f"{username}\n", encoding="utf-8")
    pending_file.replace(username_file)


def prepare_profiles(profiles_dir):
    # Move the whole Chromium data directory so Local State travels with Default.
    # The temporary sibling also lets the next launch finish an interrupted move.
    staging_dir = profiles_dir.with_name(f".{profiles_dir.name}-migration")
    existing_profile = staging_dir / "Existing"
    parent_fd = os.open(profiles_dir.parent, os.O_RDONLY)
    try:
        fcntl.flock(parent_fd, fcntl.LOCK_EX)
        if (profiles_dir / "Local State").is_file():
            browser_lock = profiles_dir / "SingletonLock"
            if browser_lock.exists() or browser_lock.is_symlink():
                raise OSError("Close Babu's Chromium browser before moving its existing profile.")
            staging_dir.mkdir(mode=0o700, exist_ok=True)
            if existing_profile.exists():
                raise OSError("Both the original and staged browser profiles exist.")
            profiles_dir.rename(existing_profile)
        if existing_profile.is_dir():
            staging_dir.rename(profiles_dir)
        profiles_dir.mkdir(mode=0o700, exist_ok=True)
    finally:
        os.close(parent_fd)


def arrow_menu(screen, options, title):
    username_style = 0
    if curses.has_colors():
        try:
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_RED, -1)
            username_style = curses.color_pair(1) | curses.A_BOLD
        except curses.error:
            pass

    selected = 0
    while True:
        height, width = screen.getmaxyx()
        if height < 4 or width < 8:
            raise curses.error("Terminal is too small for the menu.")
        visible_rows = height - 3
        first = max(0, selected - visible_rows + 1)

        screen.erase()
        screen.addnstr(0, 0, title, width - 1)
        for index in range(first, min(first + visible_rows, len(options))):
            name, username = options[index]
            prefix = "> " if index == selected else "  "
            screen.addnstr(index - first + 1, 0, prefix + name, width - 1)
            _, column = screen.getyx()
            if username and column < width - 1:
                screen.addnstr(f" @{username}", width - column - 1, username_style)
        screen.addnstr(height - 1, 0, "Up/Down to move, Enter to select, Esc to quit", width - 1)
        screen.refresh()

        key = screen.getch()
        if key == curses.KEY_UP:
            selected = (selected - 1) % len(options)
        elif key == curses.KEY_DOWN:
            selected = (selected + 1) % len(options)
        elif key in (10, 13, curses.KEY_ENTER):
            return selected
        elif key == 27:
            return None


def choose_option(options, *, title="Choose an Instagram profile", prompt="Profile number, or q to quit: "):
    if sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM", "dumb") != "dumb":
        try:
            return curses.wrapper(arrow_menu, options, title)
        except curses.error:
            pass

    print(title)
    for number, (name, username) in enumerate(options, start=1):
        suffix = f" @{username}" if username else ""
        print(f"  {number}. {name}{suffix}")
    while True:
        answer = input(prompt).strip().lower()
        if answer == "q":
            return None
        if answer in {str(number) for number in range(1, len(options) + 1)}:
            return int(answer) - 1
        print("Choose a number from the list.")


def choose_profile(profiles_dir):
    prepare_profiles(profiles_dir)
    while True:
        profiles = sorted(
            (folder for folder in profiles_dir.iterdir() if folder.is_dir() and not folder.is_symlink()),
            key=lambda folder: folder.name.casefold(),
        )
        options = [(folder.name, read_instagram_username(folder)) for folder in profiles]
        options.append(("+ Add a new profile", None))
        selected = choose_option(options)
        if selected is None:
            return None
        if selected < len(profiles):
            return profiles[selected]

        while True:
            name = input("New profile name (Enter to go back): ").strip()
            if not name:
                break
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,47}", name):
                print("Use 1–48 letters, digits, spaces, underscores, or hyphens, starting with a letter or digit.")
                continue
            if any(path.name.casefold() == name.casefold() for path in profiles_dir.iterdir()):
                print("That profile name is already in use.")
                continue
            profile_dir = profiles_dir / name
            try:
                profile_dir.mkdir(mode=0o700)
            except FileExistsError:
                print("That profile name is already in use.")
                continue
            return profile_dir
