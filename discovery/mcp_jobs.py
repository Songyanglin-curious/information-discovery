import json
import subprocess
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client


class ToolUnavailable(RuntimeError):
    pass


def registered_server(name):
    try:
        result = subprocess.run(
            ["codex", "mcp", "get", name, "--json"], capture_output=True, check=True,
            timeout=10, encoding="utf-8",
        )
        config = json.loads(result.stdout)
        transport = config["transport"]
        if not config["enabled"] or transport["type"] != "stdio":
            raise ToolUnavailable("已注册的 MCP 未启用或不是 stdio 服务")
        env = get_default_environment()
        import os
        for key in transport.get("env_vars") or []:
            if key in os.environ:
                env[key] = os.environ[key]
        env.update(transport.get("env") or {})
        return StdioServerParameters(
            command=transport["command"], args=transport.get("args") or [],
            cwd=transport.get("cwd"), env=env,
        )
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        raise ToolUnavailable("无法读取已注册的 Codex MCP 配置") from error


@asynccontextmanager
async def connect(registry, *, params=None):
    params = params if params is not None else registered_server(registry["server"])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=45)) as session:
            remote = await session.initialize()
            if remote.serverInfo.name != "mcp-jobs" or remote.serverInfo.version != registry["version"]:
                raise ToolUnavailable("MCP 握手的服务名或版本与数据源登记不一致")
            listing = await session.list_tools()
            actual = {item.name: item.inputSchema for item in listing.tools}
            permitted = {registry["searchTool"], registry["detailTool"]}
            if not permitted <= actual.keys():
                raise ToolUnavailable("MCP 未发现所需的搜索或详情工具")
            yield JobTools(session, {name: actual[name] for name in permitted})


def prepare_liepin_candidate(registry, entry, db_path):
    entry = entry.resolve(strict=True)
    if entry.name != "mcp.js" or entry.parent.name != "dist" or not entry.is_file():
        raise ValueError("请指定候选连接器的 dist/mcp.js")
    digest = sha256()
    for file in sorted(entry.parent.rglob("*.js")):
        digest.update(file.relative_to(entry.parent).as_posix().encode("utf-8") + b"\0")
        digest.update(sha256(file.read_bytes()).digest())
    baseline = registered_server(registry["server"])
    if Path(baseline.command).name.casefold() not in {"node", "node.exe"}:
        raise ToolUnavailable("猎聘候选需要已注册连接器使用 Node.js 直接启动")
    if any(arg.endswith(".js") and Path(arg).resolve() == entry for arg in baseline.args):
        raise ValueError("请使用独立候选副本的入口")
    environment = get_default_environment()
    environment.update({
        "MCP_JOBS_PROFILE_DIR": str(db_path.parent / "liepin-candidate-profile"),
        "MCP_JOBS_ALLOW_AUTOMATION": "0",
        "MCP_JOBS_DISABLE_PLATFORM_APIS": "1",
    })
    params = StdioServerParameters(command=baseline.command, args=[str(entry)], cwd=str(entry.parent.parent),
                                   env=environment)
    return {**registry, "candidateSha256": digest.hexdigest()}, partial(connect, params=params)


class JobTools:
    def __init__(self, session, schemas):
        self.session = session
        self.schemas = schemas

    def validate(self, name, arguments):
        schema = self.schemas[name]
        if set(arguments) - schema.get("properties", {}).keys():
            raise ToolUnavailable("请求含实际 MCP schema 未声明的参数")
        Draft202012Validator(schema).validate(arguments)

    async def call(self, name, arguments):
        response = await self.session.call_tool(name, arguments)
        raw = response.model_dump(mode="json", by_alias=True, exclude_none=True)
        return unpack_response(raw), raw


def unpack_response(raw):
    payload = raw.get("structuredContent")
    content = raw.get("content", [])
    if payload is None and len(content) == 1 and content[0].get("type") == "text":
        text = content[0]["text"]
        try:
            payload = json.loads(text)
        except ValueError:
            payload = {"error": text}
    return payload if isinstance(payload, dict) else {"error": "MCP 返回了无法识别的内容"}
