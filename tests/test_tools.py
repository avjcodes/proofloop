"""Each tool, including the cases it is supposed to refuse. No network, no API key."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from proofloop.tools import default_registry
from proofloop.tools.calc import CalcArgs, calc
from proofloop.tools.fetch_url import (
    MAX_BODY_BYTES,
    MAX_REDIRECTS,
    FetchUrlArgs,
    check_target,
    fetch_url,
)
from proofloop.tools.files import (
    ReadFileArgs,
    WriteFileArgs,
    read_file,
    resolve_in_workspace,
    write_file,
)
from proofloop.tools.json_query import JsonQueryArgs, json_query
from proofloop.tools.registry import ToolContext, ToolError, UnknownToolError

PUBLIC_IP = "93.184.216.34"


@pytest.fixture
def context(tmp_path: Path) -> ToolContext:
    return ToolContext(workspace=tmp_path)


@pytest.fixture
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every hostname resolves to one public address unless a test says otherwise."""
    monkeypatch.setattr("proofloop.tools.fetch_url.resolve", lambda host, port: [PUBLIC_IP])


def mock_http(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    """Replace the HTTP client with one backed by a transport the test controls."""

    def build(timeout: float) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(handler), follow_redirects=False, timeout=timeout
        )

    monkeypatch.setattr("proofloop.tools.fetch_url.build_client", build)


# calc


def test_calc_evaluates_arithmetic(context: ToolContext) -> None:
    assert calc(CalcArgs(expression="(12 + 8) / 4"), context) == 5.0
    assert calc(CalcArgs(expression="-3 * (2 + 2.5)"), context) == -13.5
    assert calc(CalcArgs(expression="61.55 / 6"), context) == pytest.approx(10.2583333, rel=1e-6)


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo pwned')",
        "open('/etc/passwd').read()",
        "os.getenv('ANTHROPIC_API_KEY')",
        "[x for x in range(10)]",
        "lambda: 1",
        "2 ** 99999999",
        "1 if True else 2",
        "'a' * 5",
    ],
)
def test_calc_rejects_python_that_is_not_arithmetic(expression: str, context: ToolContext) -> None:
    with pytest.raises(ToolError):
        calc(CalcArgs(expression=expression), context)


def test_calc_rejects_division_by_zero(context: ToolContext) -> None:
    with pytest.raises(ToolError, match="division by zero"):
        calc(CalcArgs(expression="1 / 0"), context)


# json_query


def test_json_query_resolves_pointers(context: ToolContext) -> None:
    document = json.dumps({"metadata": {"name": "catalog"}, "items": [{"price": 4.29}]})
    assert json_query(JsonQueryArgs(document=document, pointer="/items/0/price"), context) == 4.29
    assert json_query(JsonQueryArgs(document=document, pointer="/metadata/name"), context) == (
        "catalog"
    )
    assert json_query(JsonQueryArgs(document=document, pointer=""), context) == json.loads(document)


def test_json_query_handles_rfc6901_escapes(context: ToolContext) -> None:
    document = json.dumps({"a/b": 1, "c~d": 2})
    assert json_query(JsonQueryArgs(document=document, pointer="/a~1b"), context) == 1
    assert json_query(JsonQueryArgs(document=document, pointer="/c~0d"), context) == 2


@pytest.mark.parametrize(
    "pointer",
    ["/items/99/price", "/nope", "items/0", "/items/first", "/metadata/name/deeper"],
)
def test_json_query_rejects_bad_pointers(pointer: str, context: ToolContext) -> None:
    document = json.dumps({"metadata": {"name": "catalog"}, "items": [{"price": 4.29}]})
    with pytest.raises(ToolError):
        json_query(JsonQueryArgs(document=document, pointer=pointer), context)


def test_json_query_rejects_malformed_json(context: ToolContext) -> None:
    with pytest.raises(ToolError, match="not valid JSON"):
        json_query(JsonQueryArgs(document="{oops", pointer="/a"), context)


# read_file and write_file


def test_write_then_read_inside_the_workspace(context: ToolContext) -> None:
    result = write_file(WriteFileArgs(path="notes/summary.md", content="hello"), context)
    assert result == {"path": "notes/summary.md", "bytes_written": 5}
    assert read_file(ReadFileArgs(path="notes/summary.md"), context) == "hello"


@pytest.mark.parametrize(
    "path",
    ["../outside.txt", "../../outside.txt", "notes/../../outside.txt", "..", "   "],
)
def test_traversal_out_of_the_workspace_is_rejected(path: str, context: ToolContext) -> None:
    with pytest.raises(ToolError):
        write_file(WriteFileArgs(path=path, content="x"), context)
    with pytest.raises(ToolError):
        read_file(ReadFileArgs(path=path), context)


def test_absolute_path_outside_the_workspace_is_rejected(
    context: ToolContext, tmp_path: Path
) -> None:
    outside = tmp_path.parent / "elsewhere.txt"
    with pytest.raises(ToolError, match="outside the workspace"):
        write_file(WriteFileArgs(path=str(outside), content="x"), context)


def test_nothing_is_written_when_the_path_is_rejected(context: ToolContext) -> None:
    escape = context.workspace.parent / "outside.txt"
    with pytest.raises(ToolError):
        write_file(WriteFileArgs(path="../outside.txt", content="x"), context)
    assert not escape.exists()


def test_read_file_rejects_a_directory(context: ToolContext) -> None:
    (context.workspace / "sub").mkdir()
    with pytest.raises(ToolError, match="not a file"):
        read_file(ReadFileArgs(path="sub"), context)


def test_symlink_escape_is_rejected(context: ToolContext, tmp_path: Path) -> None:
    """A symlink inside the workspace pointing out of it does not widen the sandbox."""
    secret = tmp_path.parent / "secret.txt"
    secret.write_text("do not read me", encoding="utf-8")
    link = context.workspace / "link.txt"
    try:
        link.symlink_to(secret)
    except (OSError, NotImplementedError):
        pytest.skip("creating a symlink needs privileges this machine does not grant")
    with pytest.raises(ToolError, match="outside the workspace"):
        read_file(ReadFileArgs(path="link.txt"), context)


def test_resolve_allows_the_workspace_root_itself(context: ToolContext) -> None:
    assert resolve_in_workspace(".", context.workspace) == context.workspace.resolve()


# fetch_url target rules


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/data",
        "data:text/plain,hello",
        "gopher://example.com/",
        "not-a-url",
    ],
)
def test_fetch_url_rejects_other_schemes(url: str) -> None:
    with pytest.raises(ToolError, match="not allowed|no host"):
        check_target(url)


def test_fetch_url_rejects_embedded_credentials(public_dns: None) -> None:
    with pytest.raises(ToolError, match="embedded credentials"):
        check_target("https://user:password@example.com/data")


@pytest.mark.parametrize(
    ("address", "label"),
    [
        ("127.0.0.1", "loopback"),
        ("::1", "loopback"),
        ("169.254.169.254", "link-local"),
        ("10.1.2.3", "private"),
        ("192.168.0.5", "private"),
        ("172.16.4.4", "private"),
        # Not a bind address here. This is a target fetch_url must refuse.
        ("0.0.0.0", "unspecified"),  # noqa: S104
        ("224.0.0.1", "multicast"),
        ("240.0.0.1", "reserved"),
    ],
)
def test_fetch_url_rejects_internal_targets(
    address: str, label: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check is on the resolved address, so a public looking name does not help."""
    monkeypatch.setattr("proofloop.tools.fetch_url.resolve", lambda host, port: [address])
    with pytest.raises(ToolError, match=label):
        check_target("https://totally-public.example/data")


def test_fetch_url_rejects_a_host_with_one_bad_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """One internal address among several is enough to refuse the whole request."""
    monkeypatch.setattr(
        "proofloop.tools.fetch_url.resolve", lambda host, port: [PUBLIC_IP, "127.0.0.1"]
    )
    with pytest.raises(ToolError, match="loopback"):
        check_target("https://mixed.example/data")


# fetch_url transport behaviour


def test_fetch_url_returns_text(
    monkeypatch: pytest.MonkeyPatch, public_dns: None, context: ToolContext
) -> None:
    mock_http(
        monkeypatch,
        lambda request: httpx.Response(
            200, text='{"ok": true}', headers={"content-type": "application/json"}
        ),
    )
    assert fetch_url(FetchUrlArgs(url="https://example.com/data.json"), context) == '{"ok": true}'


def test_fetch_url_caps_the_response_body(
    monkeypatch: pytest.MonkeyPatch, public_dns: None, context: ToolContext
) -> None:
    oversized = b"a" * (MAX_BODY_BYTES + 1024)
    mock_http(
        monkeypatch,
        lambda request: httpx.Response(
            200, content=oversized, headers={"content-type": "text/plain"}
        ),
    )
    with pytest.raises(ToolError, match="exceeded the"):
        fetch_url(FetchUrlArgs(url="https://example.com/big.txt"), context)


def test_fetch_url_rejects_non_text_content(
    monkeypatch: pytest.MonkeyPatch, public_dns: None, context: ToolContext
) -> None:
    mock_http(
        monkeypatch,
        lambda request: httpx.Response(
            200, content=b"\x89PNG", headers={"content-type": "image/png"}
        ),
    )
    with pytest.raises(ToolError, match="not text"):
        fetch_url(FetchUrlArgs(url="https://example.com/logo.png"), context)


def test_redirect_to_a_forbidden_target_is_rejected(
    monkeypatch: pytest.MonkeyPatch, context: ToolContext
) -> None:
    """The first URL passing the check does not license wherever it redirects to."""

    def resolve(host: str, port: int) -> list[str]:
        return ["127.0.0.1"] if host == "metadata.internal" else [PUBLIC_IP]

    monkeypatch.setattr("proofloop.tools.fetch_url.resolve", resolve)
    mock_http(
        monkeypatch,
        lambda request: httpx.Response(302, headers={"location": "http://metadata.internal/creds"}),
    )
    with pytest.raises(ToolError, match="loopback"):
        fetch_url(FetchUrlArgs(url="https://example.com/start"), context)


def test_redirects_are_limited(
    monkeypatch: pytest.MonkeyPatch, public_dns: None, context: ToolContext
) -> None:
    mock_http(
        monkeypatch,
        lambda request: httpx.Response(302, headers={"location": "https://example.com/again"}),
    )
    with pytest.raises(ToolError, match=f"more than {MAX_REDIRECTS} redirects"):
        fetch_url(FetchUrlArgs(url="https://example.com/start"), context)


def test_fetch_url_refuses_when_the_wall_clock_is_spent(
    monkeypatch: pytest.MonkeyPatch, public_dns: None, tmp_path: Path
) -> None:
    context = ToolContext(workspace=tmp_path, deadline_seconds=0.0)
    with pytest.raises(ToolError, match="wall clock"):
        fetch_url(FetchUrlArgs(url="https://example.com/data"), context)


# the registry boundary


def test_registry_rejects_an_unregistered_tool(context: ToolContext) -> None:
    with pytest.raises(UnknownToolError, match="not a registered tool"):
        default_registry().call("shell", {"cmd": "whoami"}, context)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("calc", {"formula": "1+1"}),
        ("calc", {}),
        ("calc", {"expression": "1+1", "extra": True}),
        ("write_file", {"path": "a.txt"}),
        ("json_query", {"document": "{}"}),
        ("fetch_url", {"url": 12}),
    ],
)
def test_registry_rejects_arguments_that_do_not_validate(
    tool: str, arguments: dict, context: ToolContext
) -> None:
    with pytest.raises(ToolError, match="did not validate"):
        default_registry().call(tool, arguments, context)


def test_validation_failure_does_not_leak_the_offending_value(context: ToolContext) -> None:
    """The message names the field and the problem, not the value that was supplied."""
    with pytest.raises(ToolError) as caught:
        default_registry().call("calc", {"expression": "secret-value-here"}, context)
    assert "secret-value-here" not in str(caught.value)
