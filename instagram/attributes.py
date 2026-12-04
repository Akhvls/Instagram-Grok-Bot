from dataclasses import dataclass

from .modes.tools.follow import follow_profile
from .modes.tools.ping import send_ping
from .profiles import INSTAGRAM_USERNAME, choose_option


@dataclass
class Attributes:
    ping: bool = False
    follow: str | None = None

    def apply(self, page):
        if self.follow:
            follow_profile(page, self.follow)
        if self.ping and not page.is_closed():
            send_ping(page)


def choose_attributes(edit_group_memory=None):
    attributes = Attributes()
    while True:
        options = [
            ("Continue to modes", None),
            (f"Ping @cristiano — {'on' if attributes.ping else 'off'}", None),
            ("Follow" if attributes.follow else "Follow — off", attributes.follow),
        ]
        if edit_group_memory is not None:
            options.append(("Group chat memory", None))
        selected = choose_option(
            options,
            title="Choose Instagram attributes for this run",
            prompt="Attribute number, or q to quit: ",
        )
        if selected is None:
            return None
        if selected == 0:
            return attributes
        if selected == 1:
            attributes.ping = not attributes.ping
        elif selected == 3:
            edit_group_memory()
        else:
            while True:
                username = input("Username to follow (Enter to turn Follow off): ").strip().removeprefix("@").lower()
                if not username or (INSTAGRAM_USERNAME.fullmatch(username) and username not in (".", "..")):
                    attributes.follow = username or None
                    break
                print("Enter an Instagram username, such as @alex.")
