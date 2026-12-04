class Idle:
    name = "Idle"

    def run(self, page, profile_dir=None, *, username=None, account_id=None, previous_username=None, chromium=None):
        if not page.is_closed():
            input("Idle mode is active. Press Enter to close the browser and exit: ")
