"""
Owners: who they are, and which one each label of an article belongs to.

This file is the list of the owners we know about, each with a sentence that tells
an LLM what it is, and what an LLM says about one label's owner. The LLM that
translates an article first says whose screen shows each of its labels.
`prompt.py` is how it is asked.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Owner:
    """An app or website with its own translated UI strings."""

    name: str
    description: str


UNKNOWN = "unknown"
CONFIG = "config"


@dataclass(frozen=True)
class LabelOwner:
    """
    What an LLM said about one label of an article: its owner, and its spot.

    `owner` is an owner's name, "unknown", or "config" for the name or value of a
    preference. `spot` is the one of the owner's translations of the text that the
    label means. It is empty when the LLM said none fits, and None when it was
    shown no spots for the owner. `where` is the screen the label is on and what
    in the article says so, in the LLM's words.
    """

    text: str
    owner: str
    unknown_reason: str = ""
    spot: str | None = None
    where: str = ""


# Why a label has no owner we know. A label's screen can belong to something else.
UNKNOWN_REASONS = {
    "os": "the operating system: Windows, macOS, a Linux desktop, Android or iOS system "
    "screens, system dialogs, file pickers, system settings, permission prompts",
    "website": "a website that isn't in the list, like Google, Microsoft, Flathub, Snapcraft "
    "or Thunderbird's add-ons site",
    "app": "another app: another browser, an antivirus program, an email app, an add-on's "
    "own pages, or a retired Mozilla product like Firefox OS, Lockwise or ScreenshotGo",
    "unclear": "you can't tell",
}

OWNERS = {
    owner.name: owner
    for owner in (
        Owner(
            "firefox",
            "Firefox desktop on Windows, macOS or Linux: menus, the toolbar, Settings, about: "
            "pages, the PDF viewer and the installer. Includes Firefox ESR and Firefox as "
            "companies deploy it.",
        ),
        Owner(
            "firefox-enterprise",
            "The Firefox Enterprise browser, Mozilla's separate enterprise build of Firefox. "
            "Not Firefox ESR, and not regular Firefox used at a company.",
        ),
        Owner("firefox-android", "Firefox for Android, including Beta and ESR."),
        Owner("firefox-ios", "Firefox for iPhone and iPad."),
        Owner("focus-android", "Focus and Klar for Android."),
        Owner("focus-ios", "Focus and Klar for iPhone and iPad."),
        Owner("thunderbird", "Thunderbird desktop, including its calendar and address book."),
        Owner("thunderbird-android", "Thunderbird for Android."),
        Owner("mozilla-vpn", "The Mozilla VPN app on every platform."),
        Owner(
            "mozilla-account",
            "Mozilla account web pages: sign-in, sign-up, account settings and connected devices.",
        ),
        Owner("relay", "The Relay website and add-on."),
        Owner("monitor", "The Monitor website."),
        Owner("mdn-plus", "The MDN website."),
        Owner(
            "amo",
            "addons.mozilla.org, the website for Firefox add-ons and themes. Not the Add-ons "
            "Manager inside Firefox (about:addons), which is firefox, and not Thunderbird's "
            "add-ons site.",
        ),
        Owner(
            "sumo",
            "support.mozilla.org itself: its forums, Ask a Question, and the tools for editing "
            "and translating articles.",
        ),
    )
}
