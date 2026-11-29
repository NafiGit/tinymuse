"""Tool registry. A tool is a Python function plus a JSON schema.

risky=True marks actions that leave the machine or cannot be undone. The
agent loop never runs those without a human approval.
"""
import inspect

REGISTRY = {}


def tool(description, risky=False, **params):
    """@tool("Search memory", query="what to look for")"""
    def wrap(fn):
        sig = inspect.signature(fn)
        props = {n: {"type": "string", "description": params.get(n, n)}
                 for n in sig.parameters if n != "ctx"}
        required = [n for n, p in sig.parameters.items()
                    if n != "ctx" and p.default is inspect.Parameter.empty]
        REGISTRY[fn.__name__] = {
            "fn": fn, "risky": risky,
            "schema": {"type": "function", "function": {
                "name": fn.__name__, "description": description,
                "parameters": {"type": "object", "properties": props, "required": required}}},
        }
        return fn
    return wrap


def schemas(allowed=None):
    return [t["schema"] for n, t in REGISTRY.items() if allowed is None or n in allowed]
