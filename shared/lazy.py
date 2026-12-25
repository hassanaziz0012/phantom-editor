"""Import a heavy third-party module on first use instead of at start-up.

    groq = lazy("groq")            # costs nothing
    except groq.RateLimitError:    # imports groq now, the first time an attribute is read

For the client libraries that take 0.3-0.8 s to import (groq, resend, the Google API clients) in modules that
many commands load without ever calling them.
"""

import importlib
from types import ModuleType
from typing import Any


class _LazyModule(ModuleType):
    def __getattr__(self, name: str) -> Any:
        # Reached only for names not set on the proxy itself: read them from the real module every time, so a
        # test that patches the real module is seen here too. import_module is a dict lookup once loaded.
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return getattr(importlib.import_module(self.__name__), name)


def lazy(name: str) -> Any:
    return _LazyModule(name)
