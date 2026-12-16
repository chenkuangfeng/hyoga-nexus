"""高频通知、慢消费与控制消息保序测试。"""
import asyncio
import json
from types import SimpleNamespace

from nexus_runtimes.adapters.codex.buffer import AppServerWireEvent, WireBuffer
from nexus_runtimes.adapters.codex.client import AsyncCodexAppServerClient


def delta(text, item="one"):
    return AppServerWireEvent("notification", {
        "method": "item/agentMessage/delta",
        "params": {"threadId": "a", "turnId": "b", "itemId": item, "delta": text},
    })


def test_large_stream_is_lossless_and_bounded():
    buffer = WireBuffer()
    for _ in range(100_000):
        assert buffer.offer(delta("雪"), 128)
    assert buffer.merged > 98_000
    assert buffer.peak_bytes == 12_800_000
    assert buffer.offer(delta("after", "two"), 128)
    assert buffer.offer(AppServerWireEvent("eof", {}), 0)
    text = "".join(buffer.get_nowait().payload["params"]["delta"] for _ in range(buffer.qsize() - 2))
    assert text == "雪" * 100_000
    assert buffer.get_nowait() == delta("after", "two")
    assert buffer.get_nowait().kind == "eof" and not buffer.ready.is_set()


def test_control_reserve_and_stream_overflow():
    buffer = WireBuffer(capacity=1, byte_limit=100)
    assert buffer.offer(delta("a"), 100)
    assert buffer.offer(AppServerWireEvent("server_request", {"id": 1}), 100)
    assert not buffer.offer(delta("b"), 100)
    assert buffer.overflowed
    assert buffer.offer(AppServerWireEvent("eof", {}), 0)
    assert [buffer.get_nowait().kind for _ in range(3)] == ["notification", "server_request", "eof"]


def test_rpc_bypasses_backlog_and_adjacent_approvals_survive():
    async def run():
        client = AsyncCodexAppServerClient()
        stream = asyncio.StreamReader()
        client._proc = SimpleNamespace(stdout=stream)
        response = asyncio.get_running_loop().create_future()
        client._pending[42] = response
        assert await client.next_event(timeout=0.001) is None
        for message in (delta("before").payload, {"id": 1, "method": "approve"},
                        {"id": 2, "method": "approve"}, {"id": 42, "result": {}}, delta("after").payload):
            stream.feed_data(json.dumps(message).encode() + b"\n")
        stream.feed_eof()
        await asyncio.wait_for(client._read_stdout(), 1)
        assert response.result()["result"] == {}
        assert await client.next_event() == delta("before")
        assert [event.payload["id"] for event in client.drain_nowait(2)] == [1, 2]
        assert await client.next_event() == delta("after")
        assert (await client.next_event()).kind == "eof"

    asyncio.run(run())
