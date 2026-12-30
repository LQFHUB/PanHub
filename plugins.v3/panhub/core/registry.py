# SPDX-License-Identifier: GPL-3.0-or-later
"""驱动注册表与账号运行时实例缓存。"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional, Type

from .models import ProviderCapabilities
from .provider import CloudProvider


class ProviderRegistry:
    """线程安全的驱动注册表。

    - 注册表保存 ``provider_id -> CloudProvider 子类``；
    - 运行时缓存按 ``(provider_id, account_id)`` 复用账号级驱动实例；
    - 支持工厂函数构造实例，以及统一关闭清理。
    """

    def __init__(self) -> None:
        self._providers: dict[str, Type[CloudProvider]] = {}
        self._runtimes: dict[tuple[str, str], CloudProvider] = {}
        self._factories: dict[str, Callable[..., CloudProvider]] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 驱动注册
    # ------------------------------------------------------------------
    def register(
        self,
        provider_id: Any,
        provider_cls: Optional[Type[CloudProvider]] = None,
        *,
        overwrite: bool = False,
        factory: Optional[Callable[..., CloudProvider]] = None,
    ) -> Any:
        """注册驱动类，既可显式调用也可作为类装饰器使用。

        支持 ``register("p115", P115Provider)`` 与 ``register(P115Provider)`` 两种写法。
        """
        if isinstance(provider_id, type) and issubclass(provider_id, CloudProvider):
            provider_cls = provider_id
            provider_id = getattr(provider_id, "provider_id", provider_id.__name__.lower())
            if not provider_id or provider_id == "base":
                provider_id = provider_cls.__name__.lower()
        if provider_cls is None:
            def decorator(cls: Type[CloudProvider]) -> Type[CloudProvider]:
                self.register(provider_id, cls, overwrite=overwrite, factory=factory)
                return cls

            return decorator
        with self._lock:
            if provider_id in self._providers and not overwrite:
                existing = self._providers[provider_id]
                if existing is provider_cls:
                    return provider_cls
                raise ValueError(f"provider already registered: {provider_id}")
            if not isinstance(provider_cls, type) or not issubclass(provider_cls, CloudProvider):
                raise TypeError("provider_cls must be a subclass of CloudProvider")
            self._providers[provider_id] = provider_cls
            if factory is not None:
                self._factories[provider_id] = factory
        return provider_cls

    def unregister(self, provider_id: str) -> bool:
        """注销驱动并关闭其所有账号运行时实例。"""
        with self._lock:
            self._providers.pop(provider_id, None)
            self._factories.pop(provider_id, None)
            keys = [k for k in self._runtimes if k[0] == provider_id]
            runtimes = [self._runtimes.pop(k) for k in keys]
        for runtime in runtimes:
            self._safe_close(runtime)
        return bool(keys)

    def get(self, provider_id: str) -> Optional[Type[CloudProvider]]:
        with self._lock:
            return self._providers.get(provider_id)

    def get_provider_class(self, provider_id: str) -> Optional[Type[CloudProvider]]:
        return self.get(provider_id)

    def get_capabilities(self, provider_id: str) -> Optional[dict[str, Any]]:
        for item in self.list_providers():
            if item["provider_id"] == provider_id:
                return item["capabilities"]
        return None

    def require(self, provider_id: str) -> Type[CloudProvider]:
        cls = self.get(provider_id)
        if cls is None:
            raise KeyError(f"provider not registered: {provider_id}")
        return cls

    def list_provider_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._providers)

    def list_providers(self) -> list[dict[str, Any]]:
        """列举所有已注册驱动及其能力声明。"""
        with self._lock:
            items = list(self._providers.items())
        result: list[dict[str, Any]] = []
        for provider_id, cls in sorted(items, key=lambda kv: kv[0]):
            caps: Optional[ProviderCapabilities] = None
            try:
                if isinstance(cls, type):
                    try:
                        instance = cls()
                    except Exception:
                        instance = None
                    if instance is not None:
                        caps = instance.capabilities()
                        self._safe_close(instance)
                if caps is None and hasattr(cls, "capabilities"):
                    caps = cls.capabilities()  # type: ignore[misc]
            except Exception:
                caps = None
            result.append(
                {
                    "provider_id": provider_id,
                    "class": cls.__name__,
                    "capabilities": caps.as_dict() if caps is not None else {},
                }
            )
        return result

    # ------------------------------------------------------------------
    # 账号运行时实例缓存
    # ------------------------------------------------------------------
    def get_instance(self, provider_id: str, account_id: str, **kwargs: Any) -> CloudProvider:
        key = (provider_id, account_id)
        with self._lock:
            existing = self._runtimes.get(key)
            if existing is not None:
                return existing
        instance = self._create_instance(provider_id, account_id, **kwargs)
        with self._lock:
            existing = self._runtimes.get(key)
            if existing is not None:
                self._safe_close(instance)
                return existing
            self._runtimes[key] = instance
            return instance

    def _create_instance(self, provider_id: str, account_id: str, **kwargs: Any) -> CloudProvider:
        with self._lock:
            factory = self._factories.get(provider_id)
            cls = self._providers.get(provider_id)
        if factory is not None:
            try:
                return factory(account_id=account_id, **kwargs)
            except TypeError:
                return factory(account_id, **kwargs)
        if cls is None:
            raise KeyError(f"provider not registered: {provider_id}")
        try:
            return cls(account_id=account_id, **kwargs)
        except TypeError:
            return cls(**kwargs)

    get_runtime = get_instance

    def get_cached_instance(self, provider_id: str, account_id: str) -> Optional[CloudProvider]:
        with self._lock:
            return self._runtimes.get((provider_id, account_id))

    def pop_instance(self, provider_id: str, account_id: str) -> Optional[CloudProvider]:
        with self._lock:
            runtime = self._runtimes.pop((provider_id, account_id), None)
        if runtime is not None:
            self._safe_close(runtime)
        return runtime

    def close_account(self, provider_id: str, account_id: str) -> bool:
        return self.pop_instance(provider_id, account_id) is not None

    def close_provider(self, provider_id: str) -> int:
        with self._lock:
            keys = [k for k in self._runtimes if k[0] == provider_id]
            runtimes = [self._runtimes.pop(k) for k in keys]
        for runtime in runtimes:
            self._safe_close(runtime)
        return len(runtimes)

    def close_all(self) -> None:
        """关闭并清空全部账号运行时实例（线程安全、幂等）。"""
        with self._lock:
            runtimes = list(self._runtimes.values())
            self._runtimes.clear()
        for runtime in runtimes:
            self._safe_close(runtime)

    @staticmethod
    def _safe_close(runtime: CloudProvider) -> None:
        try:
            runtime.close()
        except Exception:
            pass

    @property
    def runtime_count(self) -> int:
        with self._lock:
            return len(self._runtimes)


# 全局默认注册表（供插件与测试共享；也可自行创建独立实例）
default_registry = ProviderRegistry()


def register_provider(
    provider_id: str,
    provider_cls: Optional[Type[CloudProvider]] = None,
    *,
    overwrite: bool = False,
) -> Any:
    """向全局注册表注册驱动。"""
    return default_registry.register(provider_id, provider_cls, overwrite=overwrite)


def get_provider(provider_id: str) -> Optional[Type[CloudProvider]]:
    return default_registry.get(provider_id)
