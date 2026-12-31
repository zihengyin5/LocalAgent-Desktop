"""Unified tool registry: calculator, opt-in web, opt-in MCP.

Every call is described to the user and needs explicit approval before
execution. Results are capped and labelled untrusted where external.
"""
import json

import web

MAX_ARGS = 8000

WEB_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the public web. Returns titles, URLs and snippets.",
            "parameters": {
                "type": "object",
                "required": ["query"],
                "properties": {"query": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "Fetch one public https page as plain text.",
            "parameters": {
                "type": "object",
                "required": ["url"],
                "properties": {"url": {"type": "string"}},
            },
        },
    },
]


class ToolError(ValueError):
    pass


def parse_call(call):
    if not isinstance(call, dict):
        raise ToolError("Invalid tool call")
    function = call.get("function")
    if not isinstance(function, dict):
        raise ToolError("Invalid tool call")
    name = function.get("name")
    args = function.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except (ValueError, RecursionError):
            raise ToolError("Invalid tool arguments")
    if (not isinstance(name, str) or not name or len(name) > 128
            or not isinstance(args, dict)):
        raise ToolError("Invalid tool call")
    try:
        encoded = json.dumps(args, ensure_ascii=False)
    except (ValueError, RecursionError):
        raise ToolError("Invalid tool arguments")
    if len(encoded) > MAX_ARGS:
        raise ToolError("Tool arguments too large")
    return name, args


def describe(name, args, manager=None):
    """Human-readable approval text; also validates built-in arguments."""
    if name == "calculate":
        if set(args) != {"expression"}:
            raise ToolError("Invalid arguments")
        expr = args["expression"]
        if (not isinstance(expr, str) or len(expr) > 200
                or not all(c in "0123456789.+-*/() " for c in expr)):
            raise ToolError("Invalid expression")
        return expr
    if name == "web_search":
        if set(args) != {"query"} or not isinstance(args["query"], str) \
                or not args["query"].strip() or len(args["query"]) > 300:
            raise ToolError("Invalid search query")
        return "web_search\n" + args["query"].strip()
    if name == "web_fetch":
        if set(args) != {"url"}:
            raise ToolError("Invalid arguments")
        try:
            web.validate_url(args["url"])
        except web.WebError as exc:
            raise ToolError(str(exc))
        return "web_fetch\n" + args["url"]
    if manager is not None and manager.owns(name):
        return manager.describe(name, args)
    raise ToolError("Unknown tool: " + name)


def execute(name, args, manager=None):
    if name == "calculate":
        import core
        try:
            return str(core.calculate(args["expression"]))
        except (ValueError, SyntaxError, ArithmeticError):
            return "Invalid expression"
    if name == "web_search":
        query = args["query"].strip()
        return web.format_results(query, web.search(query))
    if name == "web_fetch":
        url, title, text = web.fetch(args["url"])
        head = "Fetched: " + url + ("\nTitle: " + title if title else "")
        return head + "\n(Untrusted web data. Verify before relying on it.)\n\n" + text
    if manager is not None and manager.owns(name):
        return manager.call(name, args)
    raise ToolError("Unknown tool: " + name)


CALC_TOOL = {
    "type": "function",
    "function": {
        "name": "calculate",
        "description": "Evaluate arithmetic with + - * / and parentheses",
        "parameters": {
            "type": "object",
            "required": ["expression"],
            "properties": {"expression": {"type": "string"}},
        },
    },
}


def specs(web_enabled=False, mcp_specs=()):
    tools = [CALC_TOOL]
    if web_enabled:
        tools.extend(WEB_TOOLS)
    tools.extend(mcp_specs)
    return tools
