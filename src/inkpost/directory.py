"""Config-file accounts plus accounts saved by the console."""

from __future__ import annotations

from inkpost.config import Account, AppConfig
from inkpost.errors import ConfigError
from inkpost.vault import DataStore


class AccountDirectory:
    def __init__(self, config: AppConfig, store: DataStore | None) -> None:
        self.config = config
        self.store = store

    def accounts(self) -> tuple[Account, ...]:
        merged = list(self.config.accounts)
        seen = {item.id for item in merged}
        if self.store is not None:
            for item in self.store.account_models():
                if item.id in seen:
                    raise ConfigError(
                        f"duplicate account id {item.id!r} is in both config.toml "
                        "and the console store"
                    )
                merged.append(item)
                seen.add(item.id)
        return tuple(merged)

    def account(self, account_id: str) -> Account:
        matches = [item for item in self.accounts() if item.id == account_id]
        if not matches:
            known = ", ".join(item.id for item in self.accounts()) or "(none)"
            raise ConfigError(f"unknown account {account_id!r}; configured accounts: {known}")
        return matches[0]
