"""Config-file accounts plus accounts saved by the console."""

from __future__ import annotations

from inkpost.config import Account, AppConfig, resolve_account
from inkpost.errors import ConfigError
from inkpost.vault import DataStore


class AccountDirectory:
    def __init__(self, config: AppConfig, store: DataStore | None) -> None:
        self.config = config
        self.store = store

    def accounts(self) -> tuple[Account, ...]:
        merged = list(self.config.accounts)
        seen = {item.id.casefold(): item.id for item in merged}
        if self.store is not None:
            for item in self.store.account_models():
                folded = item.id.casefold()
                if folded in seen:
                    previous = seen[folded]
                    if previous == item.id:
                        raise ConfigError(
                            f"duplicate account id {item.id!r} is in both config.toml "
                            "and the console store"
                        )
                    raise ConfigError(f"编号 {item.id} 和已有的 {previous} 只差大小写，请换一个")
                merged.append(item)
                seen[folded] = item.id
        return tuple(merged)

    def account(self, account_id: str) -> Account:
        return resolve_account(self.accounts(), account_id)
