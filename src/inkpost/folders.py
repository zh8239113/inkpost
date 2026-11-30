"""Special-use roles and Chinese folder-name probes."""

from __future__ import annotations

from inkpost.config import FolderOverrides
from inkpost.imap_proto import MailboxInfo

_SPECIAL_USE = {
    "\\trash": "trash",
    "\\drafts": "drafts",
    "\\sent": "sent",
    "\\junk": "junk",
}

NAME_PROBES: dict[str, tuple[str, ...]] = {
    "trash": (
        "trash",
        "deleted",
        "deleted messages",
        "deleted items",
        "已删除",
        "废件箱",
        "回收站",
    ),
    "drafts": ("drafts", "draft", "草稿箱", "草稿"),
    "sent": (
        "sent",
        "sent messages",
        "sent items",
        "sent mail",
        "已发送",
        "已发送邮件",
    ),
    "junk": (
        "junk",
        "spam",
        "junk mail",
        "junk e-mail",
        "bulk mail",
        "垃圾邮件",
        "垃圾箱",
    ),
}


def assign_roles(mailboxes: list[MailboxInfo], overrides: FolderOverrides) -> dict[str, str]:
    """Map role → decoded folder name.

    Config overrides win, then SPECIAL-USE flags, then name probes (including
    Chinese names). A configured name is used even when LIST did not return it.
    """
    roles: dict[str, str] = {}
    override_map = {
        "trash": overrides.trash,
        "drafts": overrides.drafts,
        "sent": overrides.sent,
        "junk": overrides.junk,
    }
    for role, name in override_map.items():
        if name:
            roles[role] = name
    for box in mailboxes:
        for flag in box.flags:
            role = _SPECIAL_USE.get(flag.lower())
            if role and role not in roles:
                roles[role] = box.name
    probes = {role: {item.casefold() for item in names} for role, names in NAME_PROBES.items()}
    for box in mailboxes:
        folded = box.name.casefold()
        for role, names in probes.items():
            if role in roles:
                continue
            if folded in names:
                roles[role] = box.name
    return roles


def display_role(box: MailboxInfo, roles: dict[str, str]) -> str | None:
    for role, name in roles.items():
        if name == box.name:
            return role
    if any(flag.lower() == "\\inbox" for flag in box.flags) or box.name.casefold() == "inbox":
        return "inbox"
    return None
