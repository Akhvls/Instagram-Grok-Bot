from ..profiles import choose_option
from .idle import Idle
from .persistance import Persistance


MODES = (Idle, Persistance)


def choose_mode():
    selected = choose_option(
        [(mode.name, None) for mode in MODES],
        title="Choose an Instagram mode",
        prompt="Mode number, or q to quit: ",
    )
    if selected is None:
        return None
    return MODES[selected]()
