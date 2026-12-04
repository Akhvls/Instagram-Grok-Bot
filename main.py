from argparse import SUPPRESS, ArgumentParser
from datetime import datetime
from pathlib import Path

from instagram.instagram import run_instagram
from instagram.modes.tools.chat_memory import prune_chat_memory
from instagram.modes.tools.sites_profile import browser_driver_disconnected, ensure_sites_sign_in
from instagram.profiles import choose_profile


PROFILES_DIR = Path(__file__).resolve().parent / "bot-profile"


def main():
    parser = ArgumentParser(description="Run Babu’s Instagram assistant.")
    parser.add_argument("--approve-ai-google-profile", action="store_true", help=SUPPRESS)
    parser.parse_args()
    try:
        if PROFILES_DIR.is_dir():
            prune_chat_memory(PROFILES_DIR, datetime.now().astimezone())
        if not ensure_sites_sign_in():
            return
        profile_dir = choose_profile(PROFILES_DIR)
        if profile_dir is not None:
            run_instagram(profile_dir)
    except (EOFError, KeyboardInterrupt):
        print("\nExiting Babu.")
    except OSError as error:
        print(f"Could not open browser profiles: {error}")
    except Exception as error:
        if not browser_driver_disconnected(error):
            raise
        print("\nThe browser connection closed. Exiting Babu.")


if __name__ == "__main__":
    main()
