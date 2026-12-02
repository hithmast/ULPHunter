import logging

from telethon import Button
from telethon.tl.types import KeyboardButtonRow, ReplyInlineMarkup

LOGGER = logging.getLogger(__name__)


class SmartButtons:
    """Small helper for building Telegram inline keyboards.

    The bot only uses callback buttons and URL buttons. Using Telethon's
    Button.inline/Button.url keeps this compatible across Telethon versions,
    including 1.46+ where the low-level ``KeyboardButton*`` aliases changed.
    """

    def __init__(self):
        self._button = []
        self._header_button = []
        self._footer_button = []

    def button(
        self,
        text,
        callback_data=None,
        url=None,
        position=None,
        **kwargs,
    ):
        try:
            if callback_data is not None:
                data = (
                    callback_data.encode()
                    if isinstance(callback_data, str)
                    else callback_data
                )
                btn = Button.inline(text, data=data)
            elif url is not None:
                btn = Button.url(text, url=url)
            elif kwargs:
                raise ValueError(
                    "SmartButtons only supports callback_data and url buttons; "
                    f"unsupported args: {sorted(kwargs)}"
                )
            else:
                btn = Button.inline(text, data=b"")
        except Exception as e:
            LOGGER.error(f"Failed to create button: {e}")
            raise

        if not position:
            self._button.append(btn)
        elif position == "header":
            self._header_button.append(btn)
        elif position == "footer":
            self._footer_button.append(btn)
        else:
            raise ValueError(f"Unknown button position: {position}")
        return self

    def build_menu(self, b_cols=1, h_cols=8, f_cols=8):
        def rows(items, cols):
            return [items[i : i + cols] for i in range(0, len(items), cols)]

        menu = rows(self._button, b_cols)
        if self._header_button:
            menu[:0] = rows(self._header_button, h_cols)
        if self._footer_button:
            menu.extend(rows(self._footer_button, f_cols))

        return ReplyInlineMarkup(rows=[KeyboardButtonRow(buttons=row) for row in menu])

    def reset(self):
        self._button = []
        self._header_button = []
        self._footer_button = []
