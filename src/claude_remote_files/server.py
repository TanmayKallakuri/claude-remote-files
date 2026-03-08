"""
Claude Remote Files - MCP server for cross-device file access.

Run on each device, connect from Claude Code on the other device.
Supports read, write, list, search, and file info operations.
"""

import argparse
import fnmatch
import json
import os
import platform
import secrets
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_PORT = 9827
CONFIG_DIR = Path.home() / ".claude-remote-files"
CONFIG_FILE = CONFIG_DIR / "config.json"
TOKEN_FILE = CONFIG_DIR / "token"
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB read limit
MAX_SEARCH_RESULTS = 200


def load_config() -> dict:
    """Load or create default configuration."""
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text())
    return {
        "allowed_directories": [str(Path.home())],
        "denied_patterns": [
            "**/.env",
            "**/.env.*",
            "**/credentials*",
            "**/*.pem",
            "**/*.key",
            "**/id_rsa*",
            "**/.ssh/id_*",
            "**/node_modules/**",
            "**/.git/objects/**",
        ],
        "port": DEFAULT_PORT,
    }


def save_config(config: dict):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(config, indent=2))


def get_or_create_token() -> str:
    """Get existing token or generate a new one."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text().strip()
    token = secrets.token_urlsafe(32)
    TOKEN_FILE.write_text(token)
    # Restrict permissions (owner-only)
    try:
        TOKEN_FILE.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass  # Windows may not support this
    return token


# ---------------------------------------------------------------------------
# Path security
# ---------------------------------------------------------------------------

def is_path_allowed(path: Path, config: dict) -> tuple[bool, str]:
    """Check if a path is within allowed directories and not denied."""
    resolved = path.resolve()
    path_str = str(resolved)

    # Check allowed directories
    allowed = False
    for allowed_dir in config.get("allowed_directories", []):
        allowed_resolved = Path(allowed_dir).resolve()
        try:
            resolved.relative_to(allowed_resolved)
            allowed = True
            break
        except ValueError:
            continue

    if not allowed:
        return False, f"Path is outside allowed directories: {config.get('allowed_directories', [])}"

    # Check denied patterns
    for pattern in config.get("denied_patterns", []):
        if fnmatch.fnmatch(path_str, pattern) or fnmatch.fnmatch(resolved.name, pattern.split("/")[-1]):
            return False, f"Path matches denied pattern: {pattern}"

    return True, ""


# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------

config = load_config()
auth_token = get_or_create_token()

mcp = FastMCP(
    "claude-remote-files",
    instructions=f"Remote file access on {platform.node()} ({platform.system()})",
)


@mcp.tool()
def device_info() -> dict:
    """Get information about this remote device."""
    return {
        "hostname": platform.node(),
        "os": platform.system(),
        "os_version": platform.version(),
        "platform": platform.platform(),
        "home_directory": str(Path.home()),
        "allowed_directories": config.get("allowed_directories", []),
    }


@mcp.tool()
def list_directory(
    path: str,
    show_hidden: bool = False,
    pattern: Optional[str] = None,
) -> dict:
    """List files and directories at a path on this remote device.

    Args:
        path: Directory path to list (absolute or relative to home).
        show_hidden: Include hidden files/directories.
        pattern: Optional glob pattern to filter results (e.g. "*.py").
    """
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.home() / target

    allowed, reason = is_path_allowed(target, config)
    if not allowed:
        return {"error": reason}

    if not target.exists():
        return {"error": f"Path does not exist: {target}"}
    if not target.is_dir():
        return {"error": f"Not a directory: {target}"}

    entries = []
    try:
        for entry in sorted(target.iterdir()):
            name = entry.name
            if not show_hidden and name.startswith("."):
                continue
            if pattern and not fnmatch.fnmatch(name, pattern):
                continue

            entry_info = {
                "name": name,
                "type": "directory" if entry.is_dir() else "file",
                "path": str(entry),
            }
            if entry.is_file():
                try:
                    st = entry.stat()
                    entry_info["size"] = st.st_size
                    entry_info["modified"] = datetime.fromtimestamp(
                        st.st_mtime, tz=timezone.utc
                    ).isoformat()
                except OSError:
                    pass
            entries.append(entry_info)
    except PermissionError:
        return {"error": f"Permission denied: {target}"}

    return {
        "path": str(target),
        "count": len(entries),
        "entries": entries,
    }


@mcp.tool()
def read_file(
    path: str,
    offset: int = 0,
    limit: Optional[int] = None,
    encoding: str = "utf-8",
) -> dict:
    """Read a file from this remote device.

    Args:
        path: File path (absolute or relative to home).
        offset: Line number to start from (0-based).
        limit: Max number of lines to return. None = all.
        encoding: File encoding (default utf-8).
    """
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.home() / target

    allowed, reason = is_path_allowed(target, config)
    if not allowed:
        return {"error": reason}

    if not target.exists():
        return {"error": f"File does not exist: {target}"}
    if not target.is_file():
        return {"error": f"Not a file: {target}"}

    file_size = target.stat().st_size
    if file_size > MAX_FILE_SIZE:
        return {"error": f"File too large ({file_size} bytes). Max: {MAX_FILE_SIZE} bytes."}

    try:
        text = target.read_text(encoding=encoding, errors="replace")
    except PermissionError:
        return {"error": f"Permission denied: {target}"}

    lines = text.splitlines(keepends=True)
    total_lines = len(lines)

    if offset > 0:
        lines = lines[offset:]
    if limit is not None:
        lines = lines[:limit]

    return {
        "path": str(target),
        "total_lines": total_lines,
        "offset": offset,
        "lines_returned": len(lines),
        "content": "".join(lines),
    }


@mcp.tool()
def write_file(path: str, content: str, create_dirs: bool = False) -> dict:
    """Write content to a file on this remote device.

    Args:
        path: File path (absolute or relative to home).
        content: The content to write.
        create_dirs: Create parent directories if they don't exist.
    """
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.home() / target

    allowed, reason = is_path_allowed(target, config)
    if not allowed:
        return {"error": reason}

    if create_dirs:
        target.parent.mkdir(parents=True, exist_ok=True)
    elif not target.parent.exists():
        return {"error": f"Parent directory does not exist: {target.parent}. Use create_dirs=True."}

    try:
        target.write_text(content, encoding="utf-8")
    except PermissionError:
        return {"error": f"Permission denied: {target}"}

    return {
        "path": str(target),
        "bytes_written": len(content.encode("utf-8")),
        "success": True,
    }


@mcp.tool()
def search_files(
    directory: str,
    pattern: str,
    content_pattern: Optional[str] = None,
    max_results: int = 50,
    recursive: bool = True,
) -> dict:
    """Search for files by name and optionally by content on this remote device.

    Args:
        directory: Directory to search in.
        pattern: Glob pattern for file names (e.g. "*.py", "*.md").
        content_pattern: Optional text to search for inside matching files.
        max_results: Maximum number of results to return.
        recursive: Search subdirectories.
    """
    target = Path(directory).expanduser()
    if not target.is_absolute():
        target = Path.home() / target

    allowed, reason = is_path_allowed(target, config)
    if not allowed:
        return {"error": reason}

    if not target.is_dir():
        return {"error": f"Not a directory: {target}"}

    max_results = min(max_results, MAX_SEARCH_RESULTS)
    results = []
    glob_method = target.rglob if recursive else target.glob

    try:
        for match in glob_method(pattern):
            if len(results) >= max_results:
                break

            ok, _ = is_path_allowed(match, config)
            if not ok:
                continue

            entry = {
                "path": str(match),
                "type": "directory" if match.is_dir() else "file",
            }

            if content_pattern and match.is_file():
                try:
                    if match.stat().st_size > MAX_FILE_SIZE:
                        continue
                    text = match.read_text(encoding="utf-8", errors="replace")
                    if content_pattern.lower() not in text.lower():
                        continue
                    # Find matching lines
                    matching_lines = []
                    for i, line in enumerate(text.splitlines(), 1):
                        if content_pattern.lower() in line.lower():
                            matching_lines.append({"line": i, "text": line.strip()[:200]})
                            if len(matching_lines) >= 5:
                                break
                    entry["matches"] = matching_lines
                except (PermissionError, UnicodeDecodeError):
                    continue
            elif content_pattern:
                continue  # Skip directories when searching content

            if match.is_file():
                try:
                    st = match.stat()
                    entry["size"] = st.st_size
                    entry["modified"] = datetime.fromtimestamp(
                        st.st_mtime, tz=timezone.utc
                    ).isoformat()
                except OSError:
                    pass

            results.append(entry)
    except PermissionError:
        pass

    return {
        "directory": str(target),
        "pattern": pattern,
        "content_pattern": content_pattern,
        "count": len(results),
        "results": results,
    }


@mcp.tool()
def get_file_info(path: str) -> dict:
    """Get detailed info about a file or directory on this remote device.

    Args:
        path: Path to inspect.
    """
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.home() / target

    allowed, reason = is_path_allowed(target, config)
    if not allowed:
        return {"error": reason}

    if not target.exists():
        return {"error": f"Path does not exist: {target}"}

    try:
        st = target.stat()
    except PermissionError:
        return {"error": f"Permission denied: {target}"}

    info = {
        "path": str(target.resolve()),
        "name": target.name,
        "type": "directory" if target.is_dir() else "file",
        "size": st.st_size,
        "created": datetime.fromtimestamp(st.st_ctime, tz=timezone.utc).isoformat(),
        "modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        "permissions": oct(st.st_mode)[-3:],
    }

    if target.is_dir():
        try:
            children = list(target.iterdir())
            info["child_count"] = len(children)
            info["child_dirs"] = sum(1 for c in children if c.is_dir())
            info["child_files"] = sum(1 for c in children if c.is_file())
        except PermissionError:
            info["child_count"] = "permission denied"

    return info


@mcp.tool()
def copy_file_content(source_path: str) -> dict:
    """Read a file's content and metadata, ready for transfer to another device.

    Args:
        source_path: Path to the file to copy.
    """
    target = Path(source_path).expanduser()
    if not target.is_absolute():
        target = Path.home() / target

    allowed, reason = is_path_allowed(target, config)
    if not allowed:
        return {"error": reason}

    if not target.exists():
        return {"error": f"File does not exist: {target}"}
    if not target.is_file():
        return {"error": f"Not a file: {target}"}

    file_size = target.stat().st_size
    if file_size > MAX_FILE_SIZE:
        return {"error": f"File too large ({file_size} bytes). Max: {MAX_FILE_SIZE} bytes."}

    try:
        content = target.read_text(encoding="utf-8", errors="replace")
    except PermissionError:
        return {"error": f"Permission denied: {target}"}

    return {
        "source_device": platform.node(),
        "source_os": platform.system(),
        "source_path": str(target.resolve()),
        "filename": target.name,
        "size": file_size,
        "content": content,
        "instruction": "Use write_file on the target device's MCP to save this content.",
    }


# ---------------------------------------------------------------------------
# Auth middleware for SSE transport
# ---------------------------------------------------------------------------

def create_authed_app(mcp_app, token: str):
    """Wrap the MCP SSE/ASGI app with bearer token authentication."""
    from starlette.applications import Starlette
    from starlette.middleware import Middleware
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Mount, Route

    class TokenAuthMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            # Allow health check without auth
            if request.url.path == "/health":
                return JSONResponse({"status": "ok", "device": platform.node()})

            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                return JSONResponse(
                    {"error": "Missing or invalid Authorization header"},
                    status_code=401,
                )
            if auth_header[7:] != token:
                return JSONResponse({"error": "Invalid token"}, status_code=403)

            return await call_next(request)

    async def health(request):
        return JSONResponse({"status": "ok", "device": platform.node()})

    app = Starlette(
        routes=[
            Route("/health", health),
            Mount("/", app=mcp_app),
        ],
        middleware=[Middleware(TokenAuthMiddleware)],
    )
    return app


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Claude Remote Files - Cross-device file access MCP server"
    )
    parser.add_argument(
        "--port", "-p",
        type=int,
        default=config.get("port", DEFAULT_PORT),
        help=f"Port to listen on (default: {config.get('port', DEFAULT_PORT)})",
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Host to bind to (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--allow-dir", "-d",
        action="append",
        help="Add an allowed directory (can be specified multiple times)",
    )
    parser.add_argument(
        "--show-token",
        action="store_true",
        help="Display the auth token and exit",
    )
    parser.add_argument(
        "--new-token",
        action="store_true",
        help="Generate a new auth token",
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="Run in stdio mode (for local use)",
    )

    args = parser.parse_args()

    if args.new_token:
        TOKEN_FILE.unlink(missing_ok=True)
        token = get_or_create_token()
        print(f"New token generated: {token}")
        return

    if args.show_token:
        print(get_or_create_token())
        return

    if args.allow_dir:
        for d in args.allow_dir:
            abs_d = str(Path(d).resolve())
            if abs_d not in config["allowed_directories"]:
                config["allowed_directories"].append(abs_d)
        save_config(config)
        print(f"Allowed directories: {config['allowed_directories']}")

    if args.stdio:
        mcp.run(transport="stdio")
        return

    # SSE mode for remote access
    import uvicorn

    token = get_or_create_token()
    save_config(config)

    print(f"╔══════════════════════════════════════════════════════════╗")
    print(f"║        Claude Remote Files - MCP Server                 ║")
    print(f"╠══════════════════════════════════════════════════════════╣")
    print(f"║  Device:  {platform.node():<46} ║")
    print(f"║  OS:      {platform.system():<46} ║")
    print(f"║  Host:    {args.host}:{args.port:<40} ║")
    print(f"║  Token:   {token[:8]}...{token[-4:]:<39} ║")
    print(f"╠══════════════════════════════════════════════════════════╣")
    print(f"║  Allowed directories:                                   ║")
    for d in config.get("allowed_directories", []):
        print(f"║    - {d:<51} ║")
    print(f"╠══════════════════════════════════════════════════════════╣")
    print(f"║  Add to Claude Code MCP config on OTHER device:         ║")
    print(f"║                                                         ║")
    print(f"║  claude mcp add remote-<hostname> \\                     ║")
    print(f"║    --transport sse \\                                    ║")
    print(f"║    --url http://<this-ip>:{args.port}/sse \\               ║")
    print(f"║    --header 'Authorization: Bearer <token>'             ║")
    print(f"╚══════════════════════════════════════════════════════════╝")
    print()
    print(f"Full token (for config): {token}")
    print()

    # Get the SSE ASGI app from FastMCP and wrap with auth
    sse_app = mcp.sse_app()
    app = create_authed_app(sse_app, token)

    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
